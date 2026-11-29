# File: moyee_subscription_portal_manager/models/moyee_subscription_change_log.py
import logging
import re
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

try:
    from odoo.tools import html2plaintext
except Exception:
    def html2plaintext(val):
        return re.sub(r"<[^>]+>", " ", val or "").strip()


CHANGE_TYPE_SELECTION = [
    ("pause", "Paused"),
    ("resume", "Resumed"),
    ("cancel", "Cancelled / Closed"),
    ("state_change", "Status Changed"),
    ("date_change", "Next Date Changed"),
    ("skip_delivery", "Skipped Delivery"),
    ("plan_change", "Frequency / Plan Changed"),
    ("product_add", "Product Added"),
    ("product_remove", "Product Removed"),
    ("product_qty", "Quantity Changed"),
    ("product_edit", "Product Switched / Edited"),
    ("address_change", "Address Updated"),
    ("bulk_update", "Bulk Manager Update"),
    ("auto_guard", "Auto Guard / Safety Fix"),
]

SOURCE_SELECTION = [
    ("portal", "Customer Portal"),
    ("backend", "Backend (Staff)"),
    ("system", "System / Auto Guard"),
]


class MoyeeSubscriptionChangeLog(models.Model):
    _name = "moyee.subscription.change.log"
    _description = "Moyee Subscription Activity & Change Log"
    _order = "change_date desc, id desc"
    _rec_name = "summary"

    change_date = fields.Datetime(
        string="Changed On",
        default=fields.Datetime.now,
        required=True,
        index=True,
        readonly=True,
    )
    order_id = fields.Many2one(
        comodel_name="sale.order",
        string="Subscription",
        required=True,
        ondelete="cascade",
        index=True,
        readonly=True,
    )
    order_name = fields.Char(
        string="Subscription Ref",
        related="order_id.name",
        store=True,
        index=True,
        readonly=True,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Customer",
        related="order_id.partner_id",
        store=True,
        index=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        related="order_id.company_id",
        store=True,
        index=True,
        readonly=True,
    )
    subscription_state = fields.Char(
        string="Status Snapshot",
        readonly=True,
    )
    change_type = fields.Selection(
        selection=CHANGE_TYPE_SELECTION,
        string="What Changed",
        required=True,
        index=True,
        readonly=True,
    )
    source = fields.Selection(
        selection=SOURCE_SELECTION,
        string="Source",
        required=True,
        default="backend",
        index=True,
        readonly=True,
    )
    changed_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Changed By",
        default=lambda self: self.env.user,
        index=True,
        readonly=True,
    )
    product_id = fields.Many2one(
        comodel_name="product.product",
        string="Product",
        index=True,
        readonly=True,
    )
    field_name = fields.Char(string="Field", readonly=True)
    old_value = fields.Char(string="Before", readonly=True)
    new_value = fields.Char(string="After", readonly=True)
    summary = fields.Char(string="Summary", required=True, readonly=True)
    details = fields.Text(string="Details", readonly=True)
    mail_message_id = fields.Many2one(
        comodel_name="mail.message",
        string="Source Chatter Message",
        ondelete="set null",
        index=True,
        readonly=True,
    )
    change_day = fields.Date(
        string="Change Day",
        compute="_compute_change_day",
        search="_search_change_day",
        store=False,
    )
    time_range = fields.Selection(
        selection=[
            ("today", "Today"),
            ("last_7d", "Last 7 Days"),
            ("last_30d", "Last 30 Days"),
        ],
        string="Time Range",
        compute="_compute_time_range",
        search="_search_time_range",
        store=False,
    )

    def _get_user_timezone(self):
        tz_name = self.env.context.get("tz") or self.env.user.tz or "UTC"
        try:
            return pytz.timezone(tz_name)
        except Exception:
            return pytz.utc

    def _compute_change_day(self):
        user_tz = self._get_user_timezone()
        for rec in self:
            if rec.change_date:
                rec.change_day = pytz.utc.localize(rec.change_date).astimezone(user_tz).date()
            else:
                rec.change_day = False

    def _compute_time_range(self):
        user_tz = self._get_user_timezone()
        today_local = pytz.utc.localize(fields.Datetime.now()).astimezone(user_tz).date()
        for rec in self:
            if not rec.change_date:
                rec.time_range = False
                continue
            rec_day = pytz.utc.localize(rec.change_date).astimezone(user_tz).date()
            delta = (today_local - rec_day).days
            if delta == 0:
                rec.time_range = "today"
            elif 0 <= delta <= 7:
                rec.time_range = "last_7d"
            elif 0 <= delta <= 30:
                rec.time_range = "last_30d"
            else:
                rec.time_range = False

    @api.model
    def _search_time_range(self, operator, value):
        user_tz = self._get_user_timezone()
        today_local = pytz.utc.localize(fields.Datetime.now()).astimezone(user_tz).date()
        start_today = user_tz.localize(datetime.combine(today_local, time.min))
        end_today = user_tz.localize(datetime.combine(today_local + timedelta(days=1), time.min))

        if value == "today":
            s_utc = fields.Datetime.to_string(start_today.astimezone(pytz.utc).replace(tzinfo=None))
            e_utc = fields.Datetime.to_string(end_today.astimezone(pytz.utc).replace(tzinfo=None))
            if operator == "!=":
                return ["|", ("change_date", "<", s_utc), ("change_date", ">=", e_utc)]
            return [("change_date", ">=", s_utc), ("change_date", "<", e_utc)]
        if value == "last_7d":
            s_local = user_tz.localize(datetime.combine(today_local - timedelta(days=7), time.min))
            s_utc = fields.Datetime.to_string(s_local.astimezone(pytz.utc).replace(tzinfo=None))
            return [("change_date", "<" if operator == "!=" else ">=", s_utc)]
        if value == "last_30d":
            s_local = user_tz.localize(datetime.combine(today_local - timedelta(days=30), time.min))
            s_utc = fields.Datetime.to_string(s_local.astimezone(pytz.utc).replace(tzinfo=None))
            return [("change_date", "<" if operator == "!=" else ">=", s_utc)]
        return []

    @api.model
    def _search_change_day(self, operator, value):
        if not value:
            return [("change_date", operator, value)]
        target_date = fields.Date.to_date(value)
        user_tz = self._get_user_timezone()
        start_local = user_tz.localize(datetime.combine(target_date, time.min))
        end_local = user_tz.localize(datetime.combine(target_date + timedelta(days=1), time.min))
        start_utc = fields.Datetime.to_string(start_local.astimezone(pytz.utc).replace(tzinfo=None))
        end_utc = fields.Datetime.to_string(end_local.astimezone(pytz.utc).replace(tzinfo=None))

        if operator == "=":
            return [("change_date", ">=", start_utc), ("change_date", "<", end_utc)]
        if operator == "!=":
            return ["|", ("change_date", "<", start_utc), ("change_date", ">=", end_utc)]
        if operator == ">=":
            return [("change_date", ">=", start_utc)]
        if operator == ">":
            return [("change_date", ">=", end_utc)]
        if operator == "<=":
            return [("change_date", "<", end_utc)]
        if operator == "<":
            return [("change_date", "<", start_utc)]
        return [("change_date", ">=", start_utc), ("change_date", "<", end_utc)]

    @api.model
    def log_change(
        self,
        order,
        change_type,
        summary,
        *,
        source="backend",
        changed_by_id=None,
        product_id=None,
        field_name=None,
        old_value=None,
        new_value=None,
        details=None,
        change_date=None,
        mail_message_id=None,
    ):
        """Safely record a subscription change event without ever breaking the caller."""
        if not order or not order.id:
            return self.browse()
        try:
            with self.env.cr.savepoint():
                sub_state = getattr(order, "subscription_state", False) or getattr(order, "subscription_status", False) or order.state
                vals = {
                    "change_date": change_date or fields.Datetime.now(),
                    "order_id": order.id,
                    "subscription_state": str(sub_state) if sub_state else False,
                    "change_type": change_type,
                    "source": source,
                    "changed_by_id": int(changed_by_id) if changed_by_id else self.env.user.id,
                    "product_id": int(product_id) if product_id else False,
                    "field_name": field_name or False,
                    "old_value": str(old_value) if old_value not in (None, False, "") else False,
                    "new_value": str(new_value) if new_value not in (None, False, "") else False,
                    "summary": str(summary)[:512],
                    "details": str(details) if details else False,
                    "mail_message_id": int(mail_message_id) if mail_message_id else False,
                }
                return self.sudo().create(vals)
        except Exception as e:
            _logger.warning("Moyee: Failed to log subscription change on SO %s: %s", order.name, str(e))
            return self.browse()

    def action_open_subscription(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.order_id.name or _("Subscription"),
            "res_model": "sale.order",
            "res_id": self.order_id.id,
            "view_mode": "form",
            "target": "current",
        }

    @api.model
    def _classify_chatter_message(self, msg, root_partner_id=None):
        """Extract structured change metadata from a historical mail.message on sale.order."""
        body = " ".join(html2plaintext(msg.body or "").split())
        body_low = body.lower()

        is_portal = "via portal" in body_low
        if root_partner_id is None:
            root_partner = self.env.ref("base.partner_root", raise_if_not_found=False)
            root_partner_id = root_partner.id if root_partner else False
        is_bot = bool(msg.author_id and root_partner_id and msg.author_id.id == root_partner_id)
        source = "portal" if is_portal else ("system" if is_bot else "backend")

        # 1) Inspect tracking values first (state, next_invoice_date, plan_id)
        for tv in msg.tracking_value_ids:
            fname = tv.field_id.name if tv.field_id else ""
            old_v = tv.old_value_char or tv.old_value_datetime or tv.old_value_float or tv.old_value_integer or ""
            new_v = tv.new_value_char or tv.new_value_datetime or tv.new_value_float or tv.new_value_integer or ""
            if fname == "subscription_state":
                new_low = str(new_v).lower()
                old_low = str(old_v).lower()
                if "pause" in new_low or "onderbroken" in new_low:
                    ctype = "pause"
                elif ("pause" in old_low or "onderbroken" in old_low or "churn" in old_low) and ("progress" in new_low or "behandeling" in new_low):
                    ctype = "resume"
                elif "churn" in new_low or "closed" in new_low:
                    ctype = "cancel"
                else:
                    ctype = "state_change"
                return ctype, source, fname, str(old_v), str(new_v), f"Status changed: {old_v} → {new_v}", body
            if fname in ("next_invoice_date", "recurring_next_date"):
                # Skip routine automated cron advances unless portal/staff changed it
                if source == "system":
                    return None
                return "date_change", source, fname, str(old_v)[:10], str(new_v)[:10], f"Next invoice date changed: {str(old_v)[:10]} → {str(new_v)[:10]}", body
            if fname in ("plan_id", "recurring_plan_id"):
                return "plan_change", source, fname, str(old_v), str(new_v), f"Plan changed: {old_v} → {new_v}", body

        # 2) Moyee portal / soft-remove notes
        if "moyee" not in body_low:
            return None
        if "paused the subscription" in body_low:
            return "pause", "portal", "subscription_state", "In Progress", "Paused", body[:200], body
        if "resumed the subscription" in body_low:
            return "resume", "portal", "subscription_state", "Paused", "In Progress", body[:200], body
        if "cancelled/closed the subscription" in body_low:
            return "cancel", "portal", "subscription_state", "In Progress", "Churned", body[:200], body
        if "skipped next delivery" in body_low:
            return "skip_delivery", "portal", "next_invoice_date", "", "", body[:200], body
        if "updated next date" in body_low:
            return "date_change", "portal", "next_invoice_date", "", "", body[:200], body
        if "changed subscription interval" in body_low:
            return "plan_change", "portal", "plan_id", "", "", body[:200], body
        if "soft removal applied" in body_low or "converted to soft remove" in body_low:
            return "product_remove", source, "order_line", "", "", body[:200], body
        if "updated product via portal" in body_low:
            return "product_add", "portal", "order_line", "", "", body[:200], body
        if "edited line product via portal" in body_low:
            return "product_edit", "portal", "order_line", "", "", body[:200], body
        if "changed quantity via portal" in body_low:
            return "product_qty", "portal", "product_uom_qty", "", "", body[:200], body
        if "updated" in body_low and "address" in body_low:
            return "address_change", "portal", "partner_shipping_id", "", "", body[:200], body
        if "automatically updated from" in body_low:
            return "auto_guard", "system", "next_invoice_date", "", "", body[:200], body
        return None

    @api.model
    def action_sync_recent_chatter(self, days=30):
        """Idempotently backfill recent subscription changes from mail.message chatter."""
        if not (
            self.env.is_superuser()
            or self.env.user.has_group("moyee_subscription_portal_manager.group_moyee_subscription_manager")
            or self.env.user.has_group("base.group_system")
        ):
            raise AccessError(_("Only Subscription Managers or Administrators can sync historical chatter logs."))

        cutoff = fields.Datetime.now() - timedelta(days=int(days or 30))
        order_domain = [("is_subscription", "=", True)]
        if not self.env.is_superuser() and self.env.companies:
            order_domain.append(("company_id", "in", self.env.companies.ids))
        sub_orders = self.env["sale.order"].sudo().search(order_domain)
        if not sub_orders:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Activity Sync"),
                    "message": _("No subscriptions found."),
                    "type": "info",
                    "sticky": False,
                },
            }

        existing_logs = self.sudo().search([
            ("order_id", "in", sub_orders.ids),
            ("change_date", ">=", cutoff - timedelta(minutes=5)),
        ])
        existing_msg_ids = set(existing_logs.filtered("mail_message_id").mapped("mail_message_id").ids)
        # Index existing events per order so bare Odoo field-tracking messages do not duplicate
        # live portal/auto-guard/backend logs or Moyee chatter notes within ±90 seconds.
        existing_by_order = {}
        for lg in existing_logs:
            if lg.change_date:
                existing_by_order.setdefault(lg.order_id.id, []).append((lg.change_date, lg.change_type))

        messages = self.env["mail.message"].sudo().search(
            [
                ("model", "=", "sale.order"),
                ("res_id", "in", sub_orders.ids),
                ("date", ">=", cutoff),
                ("message_type", "in", ("notification", "comment")),
            ],
            order="date asc, id asc",
            limit=5000,
        )

        # Process explicit Moyee notes BEFORE bare field-tracking messages so portal/auto-guard
        # notes take precedence over accompanying empty-body tracking notifications.
        ordered_messages = sorted(
            messages,
            key=lambda m: (0 if "moyee" in (m.body or "").lower() else 1, m.date or fields.Datetime.now(), m.id),
        )

        root_partner = self.env.ref("base.partner_root", raise_if_not_found=False)
        root_partner_id = root_partner.id if root_partner else False

        orders_by_id = {o.id: o for o in sub_orders}
        Users = self.env["res.users"].sudo()
        partner_to_uid = {}
        vals_list = []

        for msg in ordered_messages:
            if msg.id in existing_msg_ids:
                continue
            order = orders_by_id.get(msg.res_id)
            if not order:
                continue
            parsed = self._classify_chatter_message(msg, root_partner_id=root_partner_id)
            if not parsed:
                continue
            ctype, source, fname, old_v, new_v, summary, details = parsed

            is_tracking_only = bool(msg.tracking_value_ids) and "moyee" not in (details or "").lower()
            if is_tracking_only and fname in ("next_invoice_date", "recurring_next_date"):
                equiv_types = {"date_change", "skip_delivery", "auto_guard", "pause", "resume"}
            elif is_tracking_only and fname == "subscription_state":
                equiv_types = {"pause", "resume", "cancel", "state_change"}
            elif is_tracking_only and fname in ("plan_id", "recurring_plan_id"):
                equiv_types = {"plan_change"}
            else:
                equiv_types = {ctype}

            order_events = existing_by_order.get(order.id, [])
            if msg.date and any(
                ev_type in equiv_types and abs((ev_dt - msg.date).total_seconds()) <= 90
                for ev_dt, ev_type in order_events
            ):
                continue

            uid = False
            if msg.author_id:
                pid = msg.author_id.id
                if pid not in partner_to_uid:
                    u = Users.with_context(active_test=False).search([("partner_id", "=", pid)], limit=1)
                    partner_to_uid[pid] = u.id if u else False
                uid = partner_to_uid[pid]
            sub_state = getattr(order, "subscription_state", False) or getattr(order, "subscription_status", False) or order.state
            ev_date = msg.date or fields.Datetime.now()
            vals_list.append({
                "change_date": ev_date,
                "order_id": order.id,
                "subscription_state": str(sub_state) if sub_state else False,
                "change_type": ctype,
                "source": source,
                "changed_by_id": uid or self.env.user.id,
                "field_name": fname or False,
                "old_value": str(old_v) if old_v not in (None, False, "") else False,
                "new_value": str(new_v) if new_v not in (None, False, "") else False,
                "summary": str(summary)[:512],
                "details": str(details) if details else False,
                "mail_message_id": msg.id,
            })
            existing_by_order.setdefault(order.id, []).append((ev_date, ctype))

        created = 0
        if vals_list:
            self.sudo().create(vals_list)
            created = len(vals_list)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Activity Sync Complete"),
                "message": _("Synced %s historical subscription change(s) from the last %s days.") % (created, days),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

