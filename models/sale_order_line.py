# File: moyee_subscription_portal_manager/models/sale_order_line.py
import re
from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_DELIVERY_KW_RE = re.compile(
    r"\b(delivery|shipping|bezorg\w*|levering\w*|verzend\w*|transport\w*|postnl|dhl|ups)\b",
    re.IGNORECASE,
)

_DISCOUNT_KW_RE = re.compile(
    r"\b(discount|korting|rabatt|promo\w*|coupon|voucher|reward)\b",
    re.IGNORECASE,
)


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'name' in vals and vals['name']:
                vals['name'] = self._clean_subscription_name(vals['name'])
        return super().create(vals_list)

    def write(self, vals):
        if 'name' in vals and vals['name']:
            vals['name'] = self._clean_subscription_name(vals['name'])
        qty_snapshots = {}
        if (
            "product_uom_qty" in vals
            and not vals.get("x_moyee_is_removed")
            and not self.env.context.get("moyee_skip_line_qty_audit")
        ):
            for l in self:
                if (
                    not l.display_type
                    and not l.x_moyee_is_removed
                    and l.order_id
                    and l.order_id.state in ("sale", "done")
                    and l._moyee_is_subscription_line()
                    and not l._moyee_is_delivery_line()
                ):
                    qty_snapshots[l.id] = float(l.product_uom_qty or 0.0)
        res = super().write(vals)
        if qty_snapshots:
            is_sys = self.env.user.id == 1
            for l in self:
                if l.id in qty_snapshots and not l.x_moyee_is_removed:
                    old_q = qty_snapshots[l.id]
                    new_q = float(l.product_uom_qty or 0.0)
                    if old_q != new_q and not is_sys:
                        pname = l.product_id.display_name if l.product_id else (l.name or "-")
                        l.order_id._moyee_log_change(
                            "product_qty",
                            _("Quantity changed in backend: %s (%s → %s)") % (pname, old_q, new_q),
                            source="backend",
                            product_id=l.product_id.id if l.product_id else False,
                            field_name="product_uom_qty",
                            old_value=str(old_q),
                            new_value=str(new_q),
                        )
        if vals.get("x_moyee_is_removed") and not self.env.context.get("moyee_skip_force_zero"):
            to_zero = self.filtered(
                lambda l: not l.display_type
                and l.x_moyee_is_removed
                and (float(l.product_uom_qty or 0.0) > 0.0 or float(l.price_unit or 0.0) != 0.0)
            )
            if to_zero:
                to_zero.sudo().with_context(moyee_skip_force_zero=True)._moyee_force_zero_qty()
        return res

    # NOTE: _prepare_invoice_line is intentionally NOT overridden anymore.
    # Removed lines are filtered out in sale.order._get_invoiceable_lines(), and
    # quantities must come from Odoo's qty_to_invoice (subscription-period aware).

    def _clean_subscription_name(self, name):
        if not name:
            return name
        # Case-insensitive replacement of (subscription) or [subscription] with optional surrounding spaces
        name = re.sub(r'\s*\(\s*subscription\s*\)', '', name, flags=re.IGNORECASE)
        name = re.sub(r'\s*\[\s*subscription\s*\]', '', name, flags=re.IGNORECASE)
        return name.strip()

    x_moyee_is_removed = fields.Boolean(
        string="Removed from Subscription",
        default=False,
        index=True,
        copy=False,
        help=(
            "If enabled, the line is considered soft-removed: it is hidden in the backend "
            "subscription UI, excluded from future invoices, and (optionally) filtered from PDFs."
        ),
    )
    x_moyee_removed_on = fields.Datetime(string="Removed On", copy=False)
    x_moyee_removed_by = fields.Many2one("res.users", string="Removed By", copy=False)
    x_moyee_remove_reason = fields.Text(string="Remove Reason", copy=False)
    x_moyee_is_delivery = fields.Boolean(
        string="Is Delivery Line (Moyee)",
        compute="_compute_x_moyee_is_delivery",
        store=False,
    )

    def _compute_x_moyee_is_delivery(self):
        for line in self:
            line.x_moyee_is_delivery = bool(not line.display_type and line._moyee_is_delivery_line())

    # -----------------------
    # Internal helpers
    # -----------------------
    def _moyee_get_portal_weight_display(self):
        self.ensure_one()
        weight_val = self._moyee_get_portal_weight_value()
        lang = (self.env.context.get('lang') or self.env.lang or '').lower()
        is_de = lang.startswith('de')
        is_nl = lang.startswith('nl')

        if weight_val == "1kg":
            return "1 kg"
        elif weight_val == "250g":
            if is_de:
                return "250 Gramm"
            elif is_nl:
                return "250 gram"
            return "250 g"
        elif weight_val == "25caps":
            if is_de:
                return "25 Kapseln"
            return "25 Capsules"

        return "—"

    def _moyee_get_portal_weight_value(self):
        self.ensure_one()
        if self.order_id:
            _, weight = self.order_id.moyee_extract_product_metadata(self.product_id)
        else:
            _, weight = self.env["sale.order"].moyee_extract_product_metadata(self.product_id)

        if weight in ("1kg", "250g", "25caps"):
            return weight

        if self.product_id:
            w = float(getattr(self.product_id, 'weight', 0.0) or 0.0)
            if w == 1.0:
                return "1kg"
            elif w == 0.25:
                return "250g"

            lname = (self.product_id.display_name or self.product_id.name or self.name or "").lower()
            if "1kg" in lname.replace(" ", "") or "1 kg" in lname:
                return "1kg"
            if "250" in lname:
                return "250g"
            if re.search(r"\b25\b", lname) or "capsule" in lname or "cups" in lname:
                return "25caps"
        return ""

    def _moyee_get_portal_grind_value(self):
        self.ensure_one()
        if self.order_id:
            grind, _ = self.order_id.moyee_extract_product_metadata(self.product_id)
        else:
            grind, _ = self.env["sale.order"].moyee_extract_product_metadata(self.product_id)
        return grind

    def _moyee_get_portal_grind_display(self):
        self.ensure_one()
        if self.product_id:
            # 1. Check if product variant has an explicit Grind attribute value
            avs = getattr(self.product_id, "product_template_attribute_value_ids", False)
            if not avs and hasattr(self.product_id, "product_variant_combination"):
                avs = self.product_id.product_variant_combination
            if avs:
                for av in avs:
                    attr_name = (av.attribute_id.name or "").lower()
                    val_name_raw = (getattr(av, "product_attribute_value_id", False) and av.product_attribute_value_id.name) or av.name or ""
                    if not val_name_raw:
                        continue
                    if ":" in val_name_raw:
                        val_name_raw = val_name_raw.split(":", 1)[-1].strip()
                    val_lower = val_name_raw.lower()

                    is_grind_attr = any(kw in attr_name for kw in ("grind", "maling", "mahlgrad", "mahlung", "brew", "zubereitung", "hoe zet je", "how do you brew", "type", "koffie", "zetwijze"))
                    if is_grind_attr or any(kw in val_lower for kw in ("whole", "boon", "bonen", "bohn", "ganz", "filter", "gemahlen", "snelfilter", "espresso", "capsule", "kapsel", "cup")):
                        return val_name_raw

        # 2. Standard key fallback
        val = self._moyee_get_portal_grind_value()
        if val == "whole":
            return _("Whole Beans")
        elif val == "filter":
            return _("Filter Grind")
        elif val == "espresso":
            return _("Espresso Grind")
        elif val == "capsules":
            return _("Capsules")
        elif val and val != "other":
            return val.capitalize()

        return _("Whole Beans")

    def _moyee_check_manager_rights(self):
        """Backend-only: allow employees (and superuser)."""
        if self.env.is_superuser():
            return
        if self.env.user.has_group("base.group_user"):
            return
        raise AccessError(_("You do not have access to manage subscription removals."))

    def _moyee_is_subscription_line(self):
        """Robust check: treat line as subscription if its order says it is."""
        self.ensure_one()
        return self.order_id._moyee_is_subscription_order() if self.order_id else False

    def _moyee_is_delivery_line(self):
        """Check if line is a delivery, shipping, or service product line."""
        self.ensure_one()
        if getattr(self, 'is_delivery', False):
            return True
        carrier = getattr(self.order_id, 'carrier_id', False)
        if carrier and self.product_id and carrier.product_id == self.product_id:
            return True
        # Word-boundary match: avoids false positives like "cups" -> "ups"
        pname = self.product_id.display_name or self.product_id.name or self.name or ""
        return bool(_DELIVERY_KW_RE.search(pname))

    def _moyee_is_discount_line(self):
        """Check if line is a discount, promo, coupon, or loyalty reward line."""
        self.ensure_one()
        if getattr(self, "reward_id", False) or getattr(self, "coupon_id", False):
            return True
        if (
            float(self.price_unit or 0.0) < 0.0
            or float(self.price_subtotal or 0.0) < 0.0
            or float(self.price_total or 0.0) < 0.0
        ):
            return True
        pname = (self.product_id.display_name if self.product_id else "") or self.name or ""
        return bool(_DISCOUNT_KW_RE.search(pname))

    @api.depends("x_moyee_is_removed")
    def _compute_qty_to_invoice(self):
        super()._compute_qty_to_invoice()
        for line in self:
            if line.x_moyee_is_removed:
                line.qty_to_invoice = 0.0

    @api.depends("x_moyee_is_removed")
    def _compute_untaxed_amount_to_invoice(self):
        super()._compute_untaxed_amount_to_invoice()
        for line in self:
            if line.x_moyee_is_removed:
                line.untaxed_amount_to_invoice = 0.0

    def _moyee_block_delivery_product(self):
        """Server-side protection: never allow 'delivery' product removal."""
        for line in self:
            if line._moyee_is_delivery_line():
                raise UserError(_("You can not delete delivery product."))

    def _moyee_soft_remove_vals(self, removed_by_user_id, reason=None, now=None):
        now = now or fields.Datetime.now()
        # NOTE: product_uom_qty is NOT set here. Setting it to qty_delivered
        # (cumulative over all subscription periods) caused every renewal to
        # re-ship that quantity for free. Qty is forced to 0 afterwards in
        # _moyee_force_zero_qty() (SQL, bypasses the "below delivered" check).
        vals = {
            "price_unit": 0.0,
            "x_moyee_is_removed": True,
            "x_moyee_removed_on": now,
            "x_moyee_removed_by": removed_by_user_id,
        }
        if reason:
            vals["x_moyee_remove_reason"] = reason
        return vals

    def _moyee_force_zero_qty(self):
        """Set ordered qty, prices, and invoiceable quantities to 0 and cancel pending stock moves for removed lines."""
        lines = self.filtered(lambda l: l.id and not l.display_type)
        if not lines:
            return
        moves = self.env["stock.move"].sudo().search([
            ("sale_line_id", "in", lines.ids),
            ("state", "not in", ("done", "cancel")),
            ("picking_code", "=", "outgoing"),
        ]) if "stock.move" in self.env else False
        if moves:
            moves._action_cancel()
        self.env.cr.execute(
            """UPDATE sale_order_line 
               SET product_uom_qty = 0, 
                   price_unit = 0, 
                   price_subtotal = 0, 
                   price_total = 0, 
                   qty_to_invoice = 0, 
                   untaxed_amount_to_invoice = 0 
               WHERE id IN %s""",
            (tuple(lines.ids),),
        )
        fields_to_invalidate = [
            "product_uom_qty",
            "price_unit",
            "price_subtotal",
            "price_total",
            "qty_to_invoice",
            "untaxed_amount_to_invoice",
        ]
        lines.invalidate_recordset(fields_to_invalidate)
        # SQL bypasses the ORM: mark dependents for recompute
        lines.modified(fields_to_invalidate)
        lines.order_id.invalidate_recordset()

    # -----------------------
    # Backend action (employees)
    # -----------------------
    def action_moyee_soft_remove(self, reason=None):
        """
        Soft remove a subscription product line:
        - product_uom_qty = 0
        - x_moyee_is_removed = True
        - track who/when/why
        - post a chatter note on the sale order
        """
        self._moyee_check_manager_rights()
        self._moyee_block_delivery_product()

        now = fields.Datetime.now()
        for line in self:
            if line.display_type:
                continue

            if not line._moyee_is_subscription_line():
                raise UserError(_("This action is only available on subscription sale orders."))

            if line.x_moyee_is_removed:
                line._moyee_force_zero_qty()
                continue

            old_qty = line.product_uom_qty
            vals = line._moyee_soft_remove_vals(self.env.user.id, reason=reason, now=now)
            line.with_context(moyee_skip_force_zero=True).write(vals)
            line._moyee_force_zero_qty()

            product_label = line.product_id.display_name if line.product_id else (line.name or _("(no product)"))
            body = Markup(_(
                "Moyee soft removal applied.<br/>"
                "- Item: %s<br/>"
                "- Action: quantity set to 0, line marked as removed<br/>"
                "- By: %s<br/>"
                "- When: %s<br/>"
                "- Reason: %s"
            )) % (
                product_label,
                self.env.user.display_name,
                fields.Datetime.to_string(now),
                reason or _("(no reason provided)"),
            )
            line.order_id.message_post(body=body, subtype_xmlid="mail.mt_note")
            line.order_id._moyee_log_change(
                "product_remove",
                _("Product removed in backend: %s (qty %s → 0)") % (product_label, old_qty),
                source="backend",
                product_id=line.product_id.id if line.product_id else False,
                field_name="order_line",
                old_value=f"{product_label} x{old_qty}",
                new_value="Removed (qty 0)",
                details=reason or False,
            )
            line.order_id._moyee_auto_recompute_delivery()

        return True

    # -----------------------
    # Portal action (customers)
    # -----------------------
    def action_moyee_soft_remove_portal(self, portal_user_id, reason=None, access_token=None):
        """Portal-safe soft remove (called by portal controllers in sudo)."""
        self._moyee_block_delivery_product()

        portal_user = self.env["res.users"].browse(int(portal_user_id)).exists()
        if not portal_user:
            raise AccessError(_("Invalid user."))
        if not self.env.user.has_group("base.group_user") and portal_user.id != self.env.user.id:
            raise AccessError(_("You cannot perform actions on behalf of another user."))

        # Ownership / access check (uses your sale.order helper)
        for line in self:
            if not line.order_id:
                raise UserError(_("Invalid subscription line."))
            line.order_id._moyee_portal_check_access(portal_user=portal_user, access_token=access_token, require_subscription=True)

        # Never allow removing the last active product via portal (prevents delivery-only renewals)
        for order in self.mapped("order_id"):
            order_targets = self.filtered(
                lambda l: l.order_id.id == order.id and not l.display_type and not l.x_moyee_is_removed
            )
            if not order_targets:
                continue
            remaining_sub_lines = order._moyee_get_sub_lines() - order_targets
            if not remaining_sub_lines:
                raise UserError(_(
                    "You cannot remove the last product from your subscription. "
                    "Please add another product first, or pause/cancel your subscription instead."
                ))

        now = fields.Datetime.now()
        for line in self:
            if line.display_type:
                continue
            if line.x_moyee_is_removed:
                line.sudo()._moyee_force_zero_qty()
                continue

            old_qty = line.product_uom_qty
            vals = line._moyee_soft_remove_vals(portal_user.id, reason=reason, now=now)
            line.sudo().with_context(moyee_skip_force_zero=True).write(vals)
            line.sudo()._moyee_force_zero_qty()

            product_label = line.product_id.display_name if line.product_id else (line.name or _("(no product)"))
            body = Markup(_(
                "Moyee soft removal applied via portal.<br/>"
                "- Item: %s<br/>"
                "- By: %s<br/>"
                "- When: %s<br/>"
                "- Reason: %s"
            )) % (
                product_label,
                portal_user.display_name,
                fields.Datetime.to_string(now),
                reason or _("(no reason provided)"),
            )

            line.order_id.sudo().message_post(
                body=body,
                subtype_xmlid="mail.mt_note",
                author_id=portal_user.partner_id.id,
            )
            line.order_id._moyee_log_change(
                "product_remove",
                _("Product removed via portal: %s (qty %s → 0)") % (product_label, old_qty),
                source="portal",
                changed_by_id=portal_user.id,
                product_id=line.product_id.id if line.product_id else False,
                field_name="order_line",
                old_value=f"{product_label} x{old_qty}",
                new_value="Removed (qty 0)",
                details=reason or False,
            )
            line.order_id._moyee_auto_recompute_delivery()

        return True

    # -----------------------
    # Convert backend "trash" into soft remove for subscriptions
    # -----------------------
    def unlink(self):
        """
        If user clicks the default trash icon on confirmed subscription lines,
        convert unlink() into soft-remove instead of error.
        """
        # only subscription product lines on confirmed orders. Delivery lines are
        # left to Odoo so that carrier changes (_remove_delivery_line) keep working.
        to_soft_remove = self.filtered(
            lambda l: (
                not l.display_type
                and l.order_id
                and l._moyee_is_subscription_line()
                and l.order_id.state in ("sale", "done")
                and not l._moyee_is_delivery_line()
            )
        )

        if to_soft_remove:
            self._moyee_check_manager_rights()

            now = fields.Datetime.now()
            for line in to_soft_remove:
                old_qty = line.product_uom_qty
                # write as employee user
                line.with_context(moyee_skip_force_zero=True).write(
                    line._moyee_soft_remove_vals(
                        self.env.user.id,
                        reason=line.x_moyee_remove_reason
                        or _("Removed via line delete (auto converted to soft remove)."),
                        now=now,
                    )
                )
                line._moyee_force_zero_qty()

                product_label = line.product_id.display_name if line.product_id else (line.name or _("(no product)"))
                line.order_id.message_post(
                    body=_("Moyee: '%s' was removed (delete action converted to soft remove).") % product_label,
                    subtype_xmlid="mail.mt_note",
                )
                line.order_id._moyee_log_change(
                    "product_remove",
                    _("Product deleted (soft-removed) in backend: %s (qty %s → 0)") % (product_label, old_qty),
                    source="backend",
                    product_id=line.product_id.id if line.product_id else False,
                    field_name="order_line",
                    old_value=f"{product_label} x{old_qty}",
                    new_value="Removed (qty 0)",
                )

        remaining = self - to_soft_remove
        if remaining:
            return super(SaleOrderLine, remaining).unlink()

        return True