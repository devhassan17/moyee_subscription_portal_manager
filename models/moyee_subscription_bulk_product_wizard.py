import logging
import re
from datetime import datetime, time
from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

_DELIVERY_KW_RE = re.compile(
    r"\b(delivery|shipping|bezorg\w*|levering\w*|verzend\w*|transport\w*|postnl|dhl|ups)\b",
    re.IGNORECASE,
)


class MoyeeSubscriptionBulkProductWizard(models.TransientModel):
    _name = "moyee.subscription.bulk.product.wizard"
    _description = "Bulk Subscription Product Addition Wizard"

    # ============================================================
    # Filter Criteria
    # ============================================================
    product_ids = fields.Many2many(
        comodel_name="product.product",
        relation="moyee_bulk_wizard_product_rel",
        column1="wizard_id",
        column2="product_id",
        string="Filter by Contained Products",
        help="Select products to filter subscriptions containing them.",
    )
    product_filter_mode = fields.Selection(
        [
            ("any", "Contains Any"),
            ("all", "Contains All"),
            ("exclude", "Does Not Contain"),
        ],
        string="Product Match Mode",
        default="any",
        required=True,
    )
    price_min = fields.Float(
        string="Min Subscription Price",
        help="Filter subscriptions with total amount >= Min Price.",
    )
    price_max = fields.Float(
        string="Max Subscription Price",
        help="Filter subscriptions with total amount <= Max Price.",
    )
    country_ids = fields.Many2many(
        comodel_name="res.country",
        relation="moyee_bulk_wizard_country_rel",
        column1="wizard_id",
        column2="country_id",
        string="Customer Country Filter",
        help="Filter subscriptions by customer country.",
    )
    subscription_age = fields.Selection(
        [
            ("all", "All Subscriptions"),
            ("new", "New Ones (Last 30 Days)"),
            ("old", "Old Ones (Older than 30 Days)"),
            ("custom", "Custom Date Range"),
        ],
        string="Subscription Age / Dates",
        default="all",
        required=True,
    )
    date_from = fields.Date(string="Order Date On / After")
    date_to = fields.Date(string="Order Date On / Before")

    subscription_state = fields.Selection(
        [
            ("active", "Active Subscriptions Only"),
            ("paused", "Paused Subscriptions Only"),
            ("all", "All Active & Paused (Excl. Churned)"),
            ("churned", "Churned / Closed Subscriptions Only"),
        ],
        string="Subscription State Filter",
        default="active",
        required=True,
    )

    # ============================================================
    # Filtered Results / Preview
    # ============================================================
    subscription_ids = fields.Many2many(
        comodel_name="sale.order",
        relation="moyee_bulk_product_wizard_sale_order_rel",
        column1="wizard_id",
        column2="order_id",
        string="Filtered Subscriptions",
        domain=[("state", "in", ["sale", "done"])],
    )
    matched_count = fields.Integer(
        string="Matched Subscriptions",
        compute="_compute_matched_count",
    )

    # ============================================================
    # Bulk Operations Target Configuration
    # ============================================================
    operation_type = fields.Selection(
        [
            ("add", "Add Product to Subscriptions"),
            ("remove", "Remove / Delete Product from Subscriptions"),
        ],
        string="Operation Type",
        default="add",
        required=True,
    )
    add_product_id = fields.Many2one(
        comodel_name="product.product",
        string="Product to Add in Bulk",
        domain=[("sale_ok", "=", True)],
        help="Select the specific product to add to all filtered subscriptions.",
    )
    add_qty = fields.Float(
        string="Quantity to Add",
        default=1.0,
    )
    add_price_unit = fields.Float(
        string="Unit Price",
        help="Unit price for the added product. Auto-filled from product list price.",
    )

    remove_product_id = fields.Many2one(
        comodel_name="product.product",
        string="Product to Remove in Bulk",
        domain=[("sale_ok", "=", True)],
        help="Select the specific product to soft-remove from all filtered subscriptions.",
    )
    remove_reason = fields.Char(
        string="Removal Reason",
        default="Bulk Product Removal Wizard",
        help="Reason logged in subscription order chatter when soft-removing this product.",
    )

    # ============================================================
    # Security & Onchange Helpers
    # ============================================================
    def _check_bulk_manager_rights(self):
        if self.env.is_superuser():
            return
        if (
            self.env.user.has_group("moyee_subscription_portal_manager.group_moyee_subscription_manager")
            or self.env.user.has_group("base.group_system")
        ):
            return
        raise AccessError(_("Only Subscription Managers or Administrators can run bulk subscription operations."))

    @api.onchange("product_ids")
    def _onchange_product_ids(self):
        if self.product_ids and len(self.product_ids) == 1:
            first_prod = self.product_ids[0]
            if not self.remove_product_id:
                self.remove_product_id = first_prod
            if not self.add_product_id:
                self.add_product_id = first_prod

    @api.onchange("add_product_id")
    def _onchange_add_product_id(self):
        if self.add_product_id:
            self.add_price_unit = getattr(self.add_product_id, "lst_price", 0.0) or getattr(self.add_product_id, "list_price", 0.0) or 0.0

    @api.depends("subscription_ids")
    def _compute_matched_count(self):
        for wizard in self:
            wizard.matched_count = len(wizard.subscription_ids)

    # ============================================================
    # Filter Execution Action (SQL-pushed, multi-company safe)
    # ============================================================
    def action_apply_filter(self):
        """Query subscriptions matching specified criteria and update subscription_ids."""
        self.ensure_one()
        self._check_bulk_manager_rights()

        SaleOrder = self.env["sale.order"]
        domain = [("state", "in", ["sale", "done"])]

        if not self.env.is_superuser() and self.env.companies:
            domain.append(("company_id", "in", self.env.companies.ids))

        if "is_subscription" in SaleOrder._fields:
            domain.append(("is_subscription", "=", True))
        elif "plan_id" in SaleOrder._fields:
            domain.append(("plan_id", "!=", False))
        elif "recurring_plan_id" in SaleOrder._fields:
            domain.append(("recurring_plan_id", "!=", False))

        # 1. Subscription state filter pushed into SQL (explicitly excludes 5_renewed / 7_upsell from active!)
        if "subscription_state" in SaleOrder._fields:
            if self.subscription_state == "active":
                domain.append(("subscription_state", "=", "3_progress"))
            elif self.subscription_state == "paused":
                domain.append(("subscription_state", "=", "4_paused"))
            elif self.subscription_state == "churned":
                domain.append(("subscription_state", "=", "6_churn"))
            else:
                domain.append(("subscription_state", "in", ("3_progress", "4_paused")))

        # 2. Country filter pushed into SQL
        if self.country_ids:
            domain.append(("partner_id.country_id", "in", self.country_ids.ids))

        # 3. Single consistent date_order filter pushed into SQL
        today = fields.Date.context_today(self)
        if self.subscription_age == "new":
            limit_dt = datetime.combine(today - relativedelta(days=30), time.min)
            domain.append(("date_order", ">=", fields.Datetime.to_string(limit_dt)))
        elif self.subscription_age == "old":
            limit_dt = datetime.combine(today - relativedelta(days=30), time.min)
            domain.append(("date_order", "<", fields.Datetime.to_string(limit_dt)))
        elif self.subscription_age == "custom":
            if self.date_from and self.date_to and self.date_from > self.date_to:
                raise UserError(_("'Order Date On / After' cannot be later than 'Order Date On / Before'."))
            if self.date_from:
                domain.append(("date_order", ">=", fields.Datetime.to_string(datetime.combine(self.date_from, time.min))))
            if self.date_to:
                domain.append(("date_order", "<=", fields.Datetime.to_string(datetime.combine(self.date_to, time.max))))

        # 4. Price Min & Max filter pushed into SQL
        if self.price_min > 0.0:
            domain.append(("amount_total", ">=", self.price_min))
        if self.price_max > 0.0:
            domain.append(("amount_total", "<=", self.price_max))

        # 5. Narrow initial candidates with SQL when product_filter_mode == 'any'
        selected_pids = set(self.product_ids.ids)
        if selected_pids and self.product_filter_mode == "any":
            domain.append(("order_line.product_id", "in", list(selected_pids)))

        orders = SaleOrder.search(domain, order="id desc")

        # Post-filter active non-removed product lines accurately in O(N)
        if selected_pids:
            matched_ids = []
            for order in orders:
                active_pids = {
                    l.product_id.id
                    for l in order.order_line
                    if not l.display_type
                    and not getattr(l, "x_moyee_is_removed", False)
                    and l.product_id
                    and float(l.product_uom_qty or 0.0) > 0.0
                }
                if self.product_filter_mode == "any" and (active_pids & selected_pids):
                    matched_ids.append(order.id)
                elif self.product_filter_mode == "all" and selected_pids.issubset(active_pids):
                    matched_ids.append(order.id)
                elif self.product_filter_mode == "exclude" and not (active_pids & selected_pids):
                    matched_ids.append(order.id)
            orders = SaleOrder.browse(matched_ids)

        self.subscription_ids = orders

        return {
            "name": _("Bulk Subscription Product Manager"),
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    # ============================================================
    # Bulk Product Addition Action
    # ============================================================
    def action_bulk_add_product(self):
        """Add the chosen product in bulk to all filtered subscriptions."""
        self.ensure_one()
        self._check_bulk_manager_rights()

        if not self.add_product_id:
            raise UserError(_("Please select a product to add."))
        if self.add_qty <= 0.0:
            raise UserError(_("Quantity must be greater than zero."))
        if self.add_price_unit < 0.0:
            raise UserError(_("Unit price cannot be negative."))
        if not self.subscription_ids:
            raise UserError(_("No subscriptions selected or found for bulk product addition."))

        OrderLine = self.env["sale.order.line"]
        product = self.add_product_id
        prod_name = product.display_name or product.name
        count = 0
        failed_orders = []

        for order in self.subscription_ids:
            if product.company_id and order.company_id and product.company_id.id != order.company_id.id:
                failed_orders.append(f"{order.name} (company mismatch)")
                continue
            try:
                with self.env.cr.savepoint():
                    currency_sym = (order.currency_id and order.currency_id.symbol) or "€"
                    existing_active = order.order_line.filtered(
                        lambda l: not l.x_moyee_is_removed and not l.display_type and l.product_id and l.product_id.id == product.id
                    )
                    existing_removed = order.order_line.filtered(
                        lambda l: l.x_moyee_is_removed and not l.display_type and l.product_id and l.product_id.id == product.id
                    )

                    if existing_active:
                        line = existing_active[0]
                        new_qty = float(line.product_uom_qty or 0.0) + self.add_qty
                        write_vals = {"product_uom_qty": new_qty}
                        if self.add_price_unit >= 0.0:
                            write_vals["price_unit"] = self.add_price_unit
                        line.with_context(moyee_skip_line_qty_audit=True).write(write_vals)
                    elif existing_removed:
                        line = existing_removed[0]
                        line.write({
                            "x_moyee_is_removed": False,
                            "x_moyee_removed_on": False,
                            "x_moyee_removed_by": False,
                            "x_moyee_remove_reason": False,
                            "price_unit": self.add_price_unit,
                        })
                        order._moyee_set_line_qty(line, self.add_qty)
                    else:
                        sibling = order._moyee_get_sub_lines()
                        vals = {
                            "order_id": order.id,
                            "product_id": product.id,
                            "product_uom_qty": self.add_qty,
                            "price_unit": self.add_price_unit,
                            "name": product.with_context(display_default_code=False).display_name or product.display_name,
                            "product_uom": product.uom_id.id,
                        }
                        if sibling:
                            sibling_line = sibling[0]
                            for fname in ("temporal_type", "pricing_id", "pricing_template_id", "billing_cycle"):
                                if fname in sibling_line._fields:
                                    val = sibling_line[fname]
                                    vals[fname] = val.id if hasattr(val, "id") else val
                        OrderLine.create(vals)

                    if hasattr(order, "_moyee_auto_recompute_delivery"):
                        order._moyee_auto_recompute_delivery()

                    order.message_post(
                        body=Markup(_("Moyee Bulk Operations: Added '%s' (Qty: %s, Price: %s%s) to subscription.")) % (
                            prod_name, self.add_qty, currency_sym, self.add_price_unit,
                        ),
                        subtype_xmlid="mail.mt_note",
                    )
                    order._moyee_log_change(
                        "bulk_update",
                        _("Bulk added '%s' (Qty: %s, Price: %s%s)") % (prod_name, self.add_qty, currency_sym, self.add_price_unit),
                        source="backend",
                        product_id=product.id,
                        field_name="order_line",
                        new_value=f"{prod_name} x{self.add_qty} @{currency_sym}{self.add_price_unit}",
                    )
                    count += 1
            except Exception as e:
                _logger.exception("Bulk product add failed for subscription SO %s: %s", order.name, e)
                failed_orders.append(f"{order.name} ({str(e)[:80]})")

        msg = _("Added '%s' to %d subscription(s).") % (prod_name, count)
        if failed_orders:
            msg += _(" Failed on %d: %s") % (len(failed_orders), ", ".join(failed_orders[:5]))

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Bulk Addition Complete") if not failed_orders else _("Bulk Addition Completed with Warnings"),
                "message": msg,
                "type": "success" if not failed_orders else "warning",
                "sticky": bool(failed_orders),
            },
        }

    # ============================================================
    # Bulk Product Soft-Removal Action
    # ============================================================
    def action_bulk_remove_product(self):
        """Soft-remove the chosen product in bulk from all filtered subscriptions."""
        self.ensure_one()
        self._check_bulk_manager_rights()

        if not self.remove_product_id:
            raise UserError(_("Please select a product to remove."))
        if not self.subscription_ids:
            raise UserError(_("No subscriptions selected or found for bulk product removal."))

        product = self.remove_product_id
        prod_name = product.display_name or product.name

        if (
            getattr(product, "is_delivery", False)
            or getattr(product, "type", "") == "service"
            or bool(_DELIVERY_KW_RE.search(prod_name))
        ):
            raise UserError(_("Delivery products cannot be removed from subscriptions."))

        now = fields.Datetime.now()
        count = 0
        lines_removed_count = 0
        skipped_last_product = []
        failed_orders = []

        for order in self.subscription_ids:
            matching_lines = order.order_line.filtered(
                lambda l: not l.x_moyee_is_removed and not l.display_type and l.product_id and l.product_id.id == product.id
            )
            if not matching_lines:
                continue

            # Guard active/paused subscriptions against becoming delivery-only (0 remaining coffee products)
            if getattr(order, "subscription_state", False) in ("3_progress", "4_paused"):
                remaining = order._moyee_get_sub_lines() - matching_lines
                if not remaining:
                    skipped_last_product.append(order.name)
                    continue

            try:
                with self.env.cr.savepoint():
                    for line in matching_lines:
                        vals = line._moyee_soft_remove_vals(self.env.user.id, reason=self.remove_reason, now=now)
                        line.with_context(moyee_skip_force_zero=True).write(vals)
                        line._moyee_force_zero_qty()
                        lines_removed_count += 1

                    order._compute_amounts()
                    if hasattr(order, "_moyee_auto_recompute_delivery"):
                        order._moyee_auto_recompute_delivery()

                    order.message_post(
                        body=Markup(_(
                            "Moyee Bulk Operations: Soft-removed '%s' from subscription.<br/>"
                            "- By: %s<br/>"
                            "- When: %s<br/>"
                            "- Reason: %s"
                        )) % (
                            prod_name,
                            self.env.user.display_name,
                            fields.Datetime.to_string(now),
                            self.remove_reason or _("(bulk operation)"),
                        ),
                        subtype_xmlid="mail.mt_note",
                    )
                    order._moyee_log_change(
                        "bulk_update",
                        _("Bulk soft-removed '%s'") % prod_name,
                        source="backend",
                        product_id=product.id,
                        field_name="order_line",
                        old_value=prod_name,
                        new_value="Removed (qty 0)",
                        details=self.remove_reason or False,
                    )
                    count += 1
            except Exception as e:
                _logger.exception("Bulk product remove failed for subscription SO %s: %s", order.name, e)
                failed_orders.append(f"{order.name} ({str(e)[:80]})")

        if count == 0 and not skipped_last_product and not failed_orders:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("No Matching Products Found"),
                    "message": _("None of the filtered subscriptions contained '%s' as an active product.") % prod_name,
                    "type": "warning",
                    "sticky": False,
                },
            }

        msg = _("Soft-removed '%s' (%d line(s)) from %d subscription(s).") % (prod_name, lines_removed_count, count)
        if skipped_last_product:
            msg += _(" Skipped %d active sub(s) where it was the last product: %s") % (
                len(skipped_last_product), ", ".join(skipped_last_product[:5])
            )
        if failed_orders:
            msg += _(" Failed on %d: %s") % (len(failed_orders), ", ".join(failed_orders[:5]))

        has_warnings = bool(skipped_last_product or failed_orders)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Bulk Removal Complete") if not has_warnings else _("Bulk Removal Completed with Warnings"),
                "message": msg,
                "type": "success" if not has_warnings else "warning",
                "sticky": has_warnings,
            },
        }
