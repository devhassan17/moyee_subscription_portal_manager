# File: moyee_subscription_portal_manager/controllers/portal.py
import json
import logging
import re
from dateutil.relativedelta import relativedelta
from urllib.parse import urlencode

from odoo import _, fields, http
from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request
from werkzeug.exceptions import NotFound

_logger = logging.getLogger(__name__)

_UNIT_TO_DAYS = {
    "day": 1,
    "week": 7,
    "month": 30,
    "year": 365,
}


def _moyee_sort_plans(plans):
    if not plans:
        return plans

    def get_plan_rank(plan):
        if "billing_period_value" in plan._fields and "billing_period_unit" in plan._fields:
            val = int(plan.billing_period_value or 0)
            unit = plan.billing_period_unit or ""
            if val > 0 and unit in _UNIT_TO_DAYS:
                return (0, val * _UNIT_TO_DAYS[unit], getattr(plan, "sequence", 999), plan.id)

        name = (plan.display_name or plan.name or "").lower().strip()
        m_week = re.search(r"(\d+)\s*(?:week|weken|woche)", name)
        if m_week:
            return (0, int(m_week.group(1)) * 7, getattr(plan, "sequence", 999), plan.id)
        if "week" in name or "woche" in name:
            return (0, 7, getattr(plan, "sequence", 999), plan.id)
        if name in ("monthly", "every month", "maandelijks", "monatlich"):
            return (0, 30, getattr(plan, "sequence", 999), plan.id)
        m_month = re.search(r"(\d+)\s*(?:month|maand|monat)", name)
        if m_month:
            return (0, int(m_month.group(1)) * 30, getattr(plan, "sequence", 999), plan.id)
        return (1, getattr(plan, "sequence", 999), plan.id, 0)

    return plans.sorted(key=get_plan_rank)


def _moyee_is_order_paused(order):
    if not order:
        return False
    if "subscription_state" in order._fields and order.subscription_state == "4_paused":
        return True
    paused_states = {"paused", "pause", "suspended", "suspend", "hold", "2_paused", "on_hold"}
    for sfield in ("subscription_state", "subscription_status"):
        if sfield in order._fields and order[sfield]:
            sval = str(order[sfield]).lower()
            if sval in paused_states or any(p in sval for p in ("pause", "suspend", "hold")):
                return True
    return False


def _moyee_get_visible_lines(order, hidden_product_ids):
    return order.order_line.filtered(
        lambda l: (
            l.display_type
            or (
                not l.x_moyee_is_removed
                and float(l.product_uom_qty or 0.0) > 0.0
                and (not hidden_product_ids or (l.product_id and l.product_id.id not in hidden_product_ids))
            )
        )
    )


def _moyee_get_close_reasons():
    SaleOrder = request.env["sale.order"]
    if "close_reason_id" in SaleOrder._fields:
        close_reason_model = SaleOrder._fields["close_reason_id"].comodel_name
        return request.env[close_reason_model].sudo().search([])
    return []


# ============================================================
# My Account page (/my/home) data provider
# ============================================================
class MoyeePortalHome(CustomerPortal):
    """Extend /my/home to provide subscription, orders, invoices, partner data."""

    def _moyee_get_config(self):
        ICP = request.env["ir.config_parameter"].sudo()

        def _get_bool(param_name, default=True):
            val = ICP.get_param(param_name, str(default))
            return str(val).lower() in ("true", "1", "yes")

        return {
            "primary_color": ICP.get_param("moyee_subscription_portal_manager.primary_color", "#E91E8C"),
            "secondary_color": ICP.get_param("moyee_subscription_portal_manager.secondary_color", "#FCE4F3"),
            "font_family": ICP.get_param("moyee_subscription_portal_manager.font_family", "system-ui"),
            "show_subscription": _get_bool("moyee_subscription_portal_manager.show_subscription", True),
            "show_overview": _get_bool("moyee_subscription_portal_manager.show_overview", True),
            "show_orders": _get_bool("moyee_subscription_portal_manager.show_orders", True),
            "show_invoices": _get_bool("moyee_subscription_portal_manager.show_invoices", True),
            "show_faq": _get_bool("moyee_subscription_portal_manager.show_faq", True),
            "show_inspire": _get_bool("moyee_subscription_portal_manager.show_inspire", True),
            "show_taf": _get_bool("moyee_subscription_portal_manager.show_taf", True),
            "show_brew_guides": _get_bool("moyee_subscription_portal_manager.show_brew_guides", True),
            "brew_guides_all_url": ICP.get_param("moyee_subscription_portal_manager.brew_guides_all_url", "/shop"),
            "show_sidebar_profile": _get_bool("moyee_subscription_portal_manager.show_sidebar_profile", True),
            "show_sidebar_upsell": _get_bool("moyee_subscription_portal_manager.show_sidebar_upsell", True),
            "show_sidebar_support": _get_bool("moyee_subscription_portal_manager.show_sidebar_support", True),
            "upsell_cta_url": ICP.get_param("moyee_subscription_portal_manager.upsell_cta_url", "/shop"),
            "support_email": ICP.get_param("moyee_subscription_portal_manager.support_email", "hello@moyeecoffee.com"),
            "inspire_eyebrow": ICP.get_param("moyee_subscription_portal_manager.inspire_eyebrow", "Do you know where your coffee comes from?"),
            "inspire_title": ICP.get_param("moyee_subscription_portal_manager.inspire_title", "Your coffee comes from Ethiopia"),
            "inspire_body": ICP.get_param("moyee_subscription_portal_manager.inspire_body", "Your Moyee coffee comes from small farmers in the Kaffa forest in Ethiopia. They receive a fair price — thanks to you."),
            "inspire_btn1_text": ICP.get_param("moyee_subscription_portal_manager.inspire_btn1_text", "Read the story"),
            "inspire_btn1_url": ICP.get_param("moyee_subscription_portal_manager.inspire_btn1_url", "/radical-impact-coffee"),
            "inspire_btn2_text": ICP.get_param("moyee_subscription_portal_manager.inspire_btn2_text", "Browse our coffee"),
            "inspire_btn2_url": ICP.get_param("moyee_subscription_portal_manager.inspire_btn2_url", "/shop"),
        }

    def _prepare_moyee_home_values(self, **kw):
        """Load Moyee /my/home data ONCE (only called by home(), never on other /my/* pages)."""
        partner = request.env.user.partner_id
        commercial = partner.commercial_partner_id
        moyee_config = self._moyee_get_config()

        SaleOrder = request.env["sale.order"].sudo()
        active_subscription = False
        has_subscription = False
        visible_lines = False
        next_date_field = False
        next_date_value = False
        current_plan_display = ""
        current_plan_id = False
        is_paused = False
        available_plans = False
        available_products = request.env["product.product"].browse()
        countries = request.env["res.country"].browse()
        min_price = 0.0
        max_price = 0.0
        product_meta_map = {}

        current_website = getattr(request, "website", False)
        current_company_id = current_website and current_website.company_id.id or request.env.company.id

        # ── Active subscription ──
        sub_domain = [
            ("partner_id.commercial_partner_id", "=", commercial.id),
            ("state", "in", ("sale", "done")),
        ]
        if current_company_id:
            sub_domain.append(("company_id", "=", current_company_id))
        if "subscription_state" in SaleOrder._fields:
            sub_domain.append(("subscription_state", "in", ("3_progress", "4_paused", "2_renewal")))
        elif "is_subscription" in SaleOrder._fields:
            sub_domain.append(("is_subscription", "=", True))

        subscriptions = SaleOrder.search(sub_domain, order="id desc")
        if subscriptions:
            sub_id = kw.get("sub_id")
            if sub_id:
                try:
                    requested_sub = subscriptions.filtered(lambda s: s.id == int(sub_id))
                    active_subscription = requested_sub[0] if requested_sub else subscriptions[0]
                except (ValueError, TypeError):
                    active_subscription = subscriptions[0]
            else:
                active_subscription = subscriptions[0]
            has_subscription = True

            # Fetch hidden products configured for the active company (always sudo for portal users)
            hidden_product_ids = set()
            company_rec = (active_subscription.company_id or request.env.company).sudo()
            if company_rec and hasattr(company_rec, "moyee_hidden_product_ids"):
                hidden_product_ids = set(company_rec.moyee_hidden_product_ids.ids)

            visible_lines = _moyee_get_visible_lines(active_subscription, hidden_product_ids)

            # Next date
            next_date_field = active_subscription._moyee_get_subscription_next_date_field_name()
            if next_date_field:
                next_date_value = active_subscription[next_date_field]

            # Plan info
            plan_field_name = False
            if hasattr(active_subscription, "_moyee_get_recurring_plan_field_name"):
                plan_field_name = active_subscription._moyee_get_recurring_plan_field_name()
            if plan_field_name and plan_field_name in active_subscription._fields and active_subscription[plan_field_name]:
                current_plan_id = active_subscription[plan_field_name].id
                current_plan_display = active_subscription[plan_field_name].display_name

            # Available plans
            try:
                available_plans = active_subscription._moyee_get_portal_changeable_plans()
            except Exception:
                _logger.exception("Moyee: Failed to get portal changeable plans.")
                available_plans = False

            if not available_plans and plan_field_name and plan_field_name in active_subscription._fields:
                try:
                    plan_model = active_subscription._fields[plan_field_name].comodel_name
                    Plan = request.env[plan_model].sudo()
                    domain = []
                    if "company_id" in Plan._fields and getattr(active_subscription, "company_id", False):
                        domain = [("company_id", "in", [False, active_subscription.company_id.id])]
                    order_by = "sequence, name, id" if "sequence" in Plan._fields else "name, id"
                    available_plans = Plan.search(domain, order=order_by)
                except Exception:
                    _logger.exception("Moyee: Failed to fetch fallback plans.")

            if available_plans:
                available_plans = _moyee_sort_plans(available_plans)

            is_paused = _moyee_is_order_paused(active_subscription)

            # Available products (for Add / Edit modals)
            try:
                available_products = active_subscription._moyee_portal_allowed_products()
            except Exception:
                _logger.exception("Moyee: Failed to get portal addable products.")

            countries = request.env["res.country"].sudo().search([], order="name, id")

            if available_products:
                prices = available_products.mapped("lst_price") or [0.0]
                min_price = min(prices)
                max_price = max(prices)

        # ── Recent orders (skip DB query if both orders & overview disabled) ──
        recent_orders = SaleOrder.browse()
        if moyee_config["show_orders"] or moyee_config["show_overview"]:
            order_domain = [
                ("partner_id.commercial_partner_id", "=", commercial.id),
                ("state", "in", ("sale", "done", "cancel")),
            ]
            if current_company_id:
                order_domain.append(("company_id", "=", current_company_id))
            recent_orders = SaleOrder.search(order_domain, order="date_order desc, id desc", limit=50)

        # ── Recent invoices ──
        AccountMove = request.env["account.move"].sudo()
        recent_invoices = AccountMove.browse()
        if moyee_config["show_invoices"] or moyee_config["show_overview"]:
            inv_domain = [
                ("partner_id.commercial_partner_id", "=", commercial.id),
                ("move_type", "in", ("out_invoice", "out_refund")),
                ("state", "=", "posted"),
            ]
            if current_company_id:
                inv_domain.append(("company_id", "=", current_company_id))
            recent_invoices = AccountMove.search(inv_domain, order="invoice_date desc, id desc", limit=50)

        # ── Portal FAQs (company-scoped) ──
        PortalFaq = request.env["moyee.portal.faq"].sudo()
        faqs = PortalFaq.browse()
        if moyee_config["show_faq"]:
            faq_domain = [("is_active", "=", True)]
            if "company_id" in PortalFaq._fields and current_company_id:
                faq_domain.append(("company_id", "in", [False, current_company_id]))
            faqs = PortalFaq.search(faq_domain)

        # ── Portal Brew Guides (company-scoped) ──
        PortalBrewGuide = request.env["moyee.portal.brew.guide"].sudo()
        brew_guides = PortalBrewGuide.browse()
        if moyee_config["show_brew_guides"]:
            guide_domain = [("is_active", "=", True)]
            if "company_id" in PortalBrewGuide._fields and current_company_id:
                guide_domain.append(("company_id", "in", [False, current_company_id]))
            brew_guides = PortalBrewGuide.search(guide_domain)

        # ── Close Reasons ──
        close_reasons = _moyee_get_close_reasons() if has_subscription else []

        # ── Session flash messages (prevents URL phishing/spoofing) ──
        moyee_home_message = request.session.pop("moyee_home_message", "") or ""
        moyee_home_error = request.session.pop("moyee_home_error", "") or ""

        # Determine selected language from the website language (not URL substrings)
        lang_code = (getattr(getattr(request, "lang", None), "code", None) or request.env.lang or "").lower()
        if lang_code.startswith("de"):
            moyee_lang = "de"
        elif lang_code.startswith("nl"):
            moyee_lang = "nl"
        else:
            moyee_lang = "en"

        # Batch-prefetch product metadata & variant map in en_US (eliminates N+1 context switches)
        variant_map = []
        if active_subscription and available_products:
            try:
                prods_en = available_products.sudo().with_context(lang="en_US")
                for p, p_en in zip(available_products, prods_en):
                    grind, weight = active_subscription.moyee_extract_product_metadata(p, product_en=p_en)
                    bold, fruity = active_subscription.moyee_extract_coffee_characteristics(p)
                    product_meta_map[p.id] = {
                        "grind": grind,
                        "weight": weight,
                        "bold": bold,
                        "fruity": fruity,
                    }
                    tmpl_name = p_en.product_tmpl_id.name or p.product_tmpl_id.name or ""
                    tmpl_name = re.sub(r"\s*\(\s*subscription\s*\)", "", tmpl_name, flags=re.IGNORECASE).strip()
                    variant_map.append({
                        "id": p.id,
                        "tmpl_id": p.product_tmpl_id.id,
                        "tmpl_name": tmpl_name,
                        "grind": grind,
                        "weight": weight,
                        "bold": bold,
                        "fruity": fruity,
                    })
            except Exception:
                _logger.exception("Moyee: Failed to build variant map.")
        variant_map_json = json.dumps(variant_map)

        # Precompute pause options resume dates using context_today
        pause_options = []
        today = fields.Date.context_today(active_subscription or request.env.user)
        base_date = next_date_value or today
        if base_date:
            month_names = [
                _("January"), _("February"), _("March"), _("April"),
                _("May"), _("June"), _("July"), _("August"),
                _("September"), _("October"), _("November"), _("December"),
            ]
            for months in (1, 2, 3, 6):
                resume_date = base_date + relativedelta(months=months)
                formatted_date = f"{resume_date.day} {month_names[resume_date.month - 1]} {resume_date.year}"
                unit_lbl = _("month") if months == 1 else _("months")
                pause_options.append({
                    "months": months,
                    "date_str": resume_date.strftime("%Y-%m-%d"),
                    "display": _("%(count)s %(unit)s (resumes %(date)s)", count=months, unit=unit_lbl, date=formatted_date),
                })

        return {
            "partner": partner,
            "has_subscription": has_subscription,
            "active_subscription": active_subscription,
            "visible_lines": visible_lines,
            "next_date_field": next_date_field,
            "next_date_value": next_date_value,
            "current_plan_display": current_plan_display,
            "current_plan_id": current_plan_id,
            "is_paused": is_paused,
            "available_plans": available_plans,
            "available_products": available_products,
            "product_meta_map": product_meta_map,
            "countries": countries,
            "min_price": min_price,
            "max_price": max_price,
            "recent_orders": recent_orders,
            "recent_invoices": recent_invoices,
            "subscriptions": subscriptions,
            "faqs": faqs,
            "brew_guides": brew_guides,
            "moyee_home_message": moyee_home_message,
            "moyee_home_error": moyee_home_error,
            "moyee_config": moyee_config,
            "variant_map_json": variant_map_json,
            "pause_options": pause_options,
            "close_reasons": close_reasons,
            "moyee_lang": moyee_lang,
        }

    def _is_moyee_redesign_active_for_user(self):
        company = getattr(request, "website", False) and request.website.company_id or request.env.company
        if not company:
            return False
        company_sudo = company.sudo()

        if "moyee_enable_portal_manager" in company_sudo._fields:
            if not company_sudo.moyee_enable_portal_manager:
                return False
        elif "moyee" not in (company.name or "").lower() and not getattr(company_sudo, "moyee_enable_user_filter", False):
            return False

        enable_user_filter = False
        if "moyee_enable_user_filter" in company_sudo._fields:
            try:
                enable_user_filter = bool(company_sudo.moyee_enable_user_filter)
            except Exception:
                enable_user_filter = False

        if enable_user_filter and "moyee_redesign_partner_ids" in company_sudo._fields:
            try:
                partner = request.env.user.partner_id
                commercial = partner.commercial_partner_id
                allowed_partners = company_sudo.moyee_redesign_partner_ids
                allowed_partner_ids = allowed_partners.ids if allowed_partners else []
                allowed_commercial_ids = allowed_partners.mapped("commercial_partner_id").ids if allowed_partners else []
                all_allowed_ids = set(allowed_partner_ids + allowed_commercial_ids)

                if partner.id not in all_allowed_ids and commercial.id not in all_allowed_ids:
                    return False
            except Exception as e:
                _logger.error("Moyee user filter error: %s", e)
                return False

        return True

    @http.route(["/my", "/my/home"], type="http", auth="user", website=True)
    def home(self, **kw):
        if not self._is_moyee_redesign_active_for_user():
            return super().home(**kw)

        values = self._prepare_portal_layout_values()
        values.update(self._prepare_moyee_home_values(**kw))
        return request.render("moyee_subscription_portal_manager.portal_my_home_moyee", values)

    @staticmethod
    def _moyee_addr_key(partner):
        return (
            (partner.street or "").strip().lower(),
            (partner.street2 or "").strip().lower(),
            (partner.city or "").strip().lower(),
            (partner.zip or "").replace(" ", "").lower(),
            partner.state_id.id,
            partner.country_id.id,
        )

    @http.route(["/my/account"], type="http", auth="user", website=True)
    def account(self, redirect=None, **post):
        partner = request.env.user.partner_id
        old_key = self._moyee_addr_key(partner) if request.httprequest.method == "POST" else None

        response = super().account(redirect=redirect, **post)
        if request.httprequest.method == "POST":
            is_redirect = getattr(response, "status_code", 200) in (301, 302, 303)
            if is_redirect and old_key != self._moyee_addr_key(partner):
                commercial = partner.commercial_partner_id
                current_website = getattr(request, "website", False)
                current_company_id = current_website and current_website.company_id.id or request.env.company.id

                SaleOrder = request.env["sale.order"].sudo()
                sub_domain = [
                    ("partner_id.commercial_partner_id", "=", commercial.id),
                    ("state", "in", ("sale", "done")),
                ]
                if current_company_id:
                    sub_domain.append(("company_id", "=", current_company_id))
                if "subscription_state" in SaleOrder._fields:
                    sub_domain.append(("subscription_state", "in", ("3_progress", "4_paused", "2_renewal")))
                elif "is_subscription" in SaleOrder._fields:
                    sub_domain.append(("is_subscription", "=", True))

                new_vals = {
                    "street": partner.street or False,
                    "street2": partner.street2 or False,
                    "city": partner.city or False,
                    "zip": partner.zip or False,
                    "state_id": partner.state_id.id or False,
                    "country_id": partner.country_id.id or False,
                }
                for sub in SaleOrder.search(sub_domain):
                    shipping_changed = False
                    new_partner_key = self._moyee_addr_key(partner)
                    for fname, addr_type in (("partner_shipping_id", "delivery"), ("partner_invoice_id", "invoice")):
                        addr = sub[fname]
                        if not addr:
                            continue
                        if addr == partner or (addr == commercial and self._moyee_addr_key(commercial) == new_partner_key):
                            # super().account() already updated partner/commercial in place
                            if fname == "partner_shipping_id":
                                shipping_changed = True
                            continue
                        if self._moyee_addr_key(addr) != old_key:
                            continue
                        if sub._moyee_partner_is_shared(addr):
                            new_addr = request.env["res.partner"].sudo().create(dict(
                                new_vals,
                                name=addr.name,
                                phone=addr.phone,
                                email=addr.email,
                                vat=addr.vat,
                                lang=addr.lang,
                                parent_id=commercial.id,
                                type=addr_type,
                            ))
                            sub.with_context(moyee_skip_backend_audit=True).write({fname: new_addr.id})
                        else:
                            addr.sudo().write(new_vals)
                        if fname == "partner_shipping_id":
                            shipping_changed = True
                    if shipping_changed:
                        sub._moyee_auto_recompute_delivery()
                        sub._moyee_log_change(
                            "address_change",
                            _("Shipping address synced from My Account profile update"),
                            source="portal",
                            changed_by_id=request.env.user.id,
                            field_name="partner_shipping_id",
                            new_value=f"{partner.street or ''} {partner.zip or ''} {partner.city or ''}".strip(),
                        )
        return response

    @http.route(["/my/orders", "/my/orders/page/<int:page>"], type="http", auth="user", website=True)
    def portal_my_orders(self, page=1, date_begin=None, date_end=None, sortby=None, **kw):
        if page == 1 and self._is_moyee_redesign_active_for_user() and self._moyee_get_config().get("show_orders", True):
            return request.redirect("/my/home#moyee-section-orders")
        return super().portal_my_orders(page=page, date_begin=date_begin, date_end=date_end, sortby=sortby, **kw)

    @http.route(["/my/invoices", "/my/invoices/page/<int:page>"], type="http", auth="user", website=True)
    def portal_my_invoices(self, page=1, date_begin=None, date_end=None, sortby=None, **kw):
        if page == 1 and self._is_moyee_redesign_active_for_user() and self._moyee_get_config().get("show_invoices", True):
            return request.redirect("/my/home#moyee-section-invoices")
        return super().portal_my_invoices(page=page, date_begin=date_begin, date_end=date_end, sortby=sortby, **kw)

    def details_form_validate(self, data, partner_creation=False):
        error, error_message = super().details_form_validate(data, partner_creation)

        name_keywords = (
            "changing your name is not allowed",
            "het wijzigen van uw naam",
            "änderung ihres namens",
            "ändern ihres namens",
        )
        company_keywords = (
            "changing your company name is not allowed",
            "het wijzigen van uw bedrijfsnaam",
            "änderung ihres firmennamens",
            "ändern ihres firmennamens",
        )

        filtered_message = []
        for msg in error_message:
            msg_lower = (msg or "").lower()
            if any(kw in msg_lower for kw in name_keywords):
                error.pop("name", None)
                continue
            if any(kw in msg_lower for kw in company_keywords):
                error.pop("company_name", None)
                continue
            filtered_message.append(msg)

        return error, filtered_message


class MoyeeSubscriptionPortal(http.Controller):
    """Portal-side subscription management (secure write-through controllers)."""

    # ------------------------------------------------------------
    # Security helpers
    # ------------------------------------------------------------
    def _moyee_get_order_sudo(self, order_id, *, access_token=None, require_subscription=True, check_state=True):
        order = request.env["sale.order"].sudo().browse(int(order_id)).exists()
        if not order:
            raise NotFound()

        try:
            order._moyee_portal_check_access(
                access_token=access_token, require_subscription=require_subscription, check_state=check_state
            )
        except AccessError:
            raise NotFound()
        return order

    def _moyee_get_line_sudo(self, order, line_id):
        line = request.env["sale.order.line"].sudo().browse(int(line_id)).exists()
        if not line or line.order_id.id != order.id:
            raise NotFound()
        return line

    def _moyee_manage_url(self, order, params=None, access_token=None):
        base = f"/my/subscriptions/{order.id}/moyee/manage"
        params = dict(params or {})
        if access_token:
            params["access_token"] = access_token
        if params:
            return base + "?" + urlencode(params)
        return base

    def _moyee_redirect_back(self, order, *, message=None, error=None, access_token=None):
        # Store flash messages in session (not URL query params) to prevent phishing/spoofing
        if message:
            request.session["moyee_home_message"] = str(message)
        if error:
            request.session["moyee_home_error"] = str(error)

        if request.env.user._is_public():
            if not order:
                return request.redirect("/web/login")
            return request.redirect(self._moyee_manage_url(order, access_token=access_token))

        params = {}
        if order and order.id and getattr(order, "is_subscription_order", False):
            params["sub_id"] = order.id
        return request.redirect("/my/home" + ("?" + urlencode(params) if params else ""))

    def _moyee_get_all_plans_portal_safe(self, order):
        """Fallback: search active plans for the order's company + shared plans."""
        plan_field = False
        if hasattr(order, "_moyee_get_recurring_plan_field_name"):
            plan_field = order._moyee_get_recurring_plan_field_name()

        if not plan_field or plan_field not in order._fields:
            return False

        plan_model = order._fields[plan_field].comodel_name
        Plan = request.env[plan_model].sudo()

        domain = []
        if "company_id" in Plan._fields and getattr(order, "company_id", False):
            domain = [("company_id", "in", [False, order.company_id.id])]

        order_by = "sequence, name, id" if "sequence" in Plan._fields else "name, id"
        return Plan.search(domain, order=order_by)

    # ------------------------------------------------------------
    # Page
    # ------------------------------------------------------------
    @http.route(
        [
            "/my/subscriptions/<int:order_id>/moyee/manage",
            "/my/subscription/<int:order_id>/moyee/manage",
        ],
        type="http",
        auth="public",
        website=True,
    )
    def moyee_subscription_manage(self, order_id, access_token=None, **kw):
        try:
            order = self._moyee_get_order_sudo(order_id, access_token=access_token, require_subscription=True)
        except UserError as e:
            if not request.env.user._is_public():
                return self._moyee_redirect_back(None, error=str(e))
            raise NotFound()

        next_date_field = order._moyee_get_subscription_next_date_field_name()
        next_date_value = order[next_date_field] if next_date_field else False

        available_products = order._moyee_portal_allowed_products()
        available_plans = order._moyee_get_portal_changeable_plans()
        if not available_plans:
            available_plans = self._moyee_get_all_plans_portal_safe(order)
        if available_plans:
            available_plans = _moyee_sort_plans(available_plans)

        plan_field_name = False
        current_plan_id = False
        if hasattr(order, "_moyee_get_recurring_plan_field_name"):
            plan_field_name = order._moyee_get_recurring_plan_field_name()
        if plan_field_name and plan_field_name in order._fields and order[plan_field_name]:
            current_plan_id = order[plan_field_name].id

        hidden_product_ids = set()
        company_rec = (order.company_id or request.env.company).sudo()
        if company_rec and hasattr(company_rec, "moyee_hidden_product_ids"):
            hidden_product_ids = set(company_rec.moyee_hidden_product_ids.ids)

        visible_lines = _moyee_get_visible_lines(order, hidden_product_ids)
        if hidden_product_ids:
            available_products = available_products.filtered(lambda p: p.id not in hidden_product_ids)

        countries = request.env["res.country"].sudo().search([], order="name, id")
        is_paused = _moyee_is_order_paused(order)

        prices = available_products.mapped("lst_price") or [0.0]
        min_price = min(prices)
        max_price = max(prices)

        close_reasons = _moyee_get_close_reasons()

        values = {
            "sale_order": order,
            "order": order,
            "next_date_field": next_date_field,
            "next_date_value": next_date_value,
            "available_products": available_products,
            "available_plans": available_plans,
            "plan_field_name": plan_field_name,
            "current_plan_id": current_plan_id,
            "visible_lines": visible_lines,
            "countries": countries,
            "is_paused": is_paused,
            "min_price": min_price,
            "max_price": max_price,
            "moyee_message": request.session.pop("moyee_home_message", "") or "",
            "moyee_error": request.session.pop("moyee_home_error", "") or "",
            "close_reasons": close_reasons,
            "access_token": access_token,
        }
        response = request.render("moyee_subscription_portal_manager.portal_subscription_manage", values)
        if access_token:
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    # ------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------
    def _moyee_run_post_action(self, order_id, access_token, fn, success_msg, require_subscription=True, check_state=True):
        order = None
        try:
            order = self._moyee_get_order_sudo(
                order_id, access_token=access_token, require_subscription=require_subscription, check_state=check_state
            )
            with request.env.cr.savepoint():
                fn(order)
        except (AccessError, UserError, ValidationError) as e:
            return self._moyee_redirect_back(order, error=str(e), access_token=access_token)
        except (ValueError, TypeError):
            return self._moyee_redirect_back(order, error=_("Invalid input value."), access_token=access_token)
        return self._moyee_redirect_back(order, message=success_msg, access_token=access_token)

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/change_interval",
            "/my/subscription/<int:order_id>/change_interval",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_change_interval(self, order_id, access_token=None, **post):
        def _do(order):
            plan_id = int(post.get("plan_id") or 0)
            order.moyee_portal_change_interval(portal_user_id=request.env.user.id, plan_id=plan_id, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Subscription interval updated successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/change_address",
            "/my/subscription/<int:order_id>/change_address",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_change_address(self, order_id, access_token=None, **post):
        def _do(order):
            shipping_vals = {
                "name": (post.get("ship_name") or "").strip(),
                "phone": (post.get("ship_phone") or "").strip(),
                "street": (post.get("ship_street") or "").strip(),
                "street2": (post.get("ship_street2") or "").strip(),
                "city": (post.get("ship_city") or "").strip(),
                "zip": (post.get("ship_zip") or "").strip(),
                "country_id": int(post.get("ship_country_id") or 0) or False,
            }
            if post.get("same_as_shipping") == "1":
                invoice_vals = dict(shipping_vals)
            else:
                invoice_vals = {
                    "name": (post.get("inv_name") or "").strip(),
                    "phone": (post.get("inv_phone") or "").strip(),
                    "street": (post.get("inv_street") or "").strip(),
                    "street2": (post.get("inv_street2") or "").strip(),
                    "city": (post.get("inv_city") or "").strip(),
                    "zip": (post.get("inv_zip") or "").strip(),
                    "country_id": int(post.get("inv_country_id") or 0) or False,
                }
            order.moyee_portal_change_address_full(
                portal_user_id=request.env.user.id,
                shipping_vals=shipping_vals,
                invoice_vals=invoice_vals,
                access_token=access_token,
            )

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Address updated successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/push_delivery_date",
            "/my/subscription/<int:order_id>/push_delivery_date",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_push_delivery_date(self, order_id, access_token=None, **post):
        def _do(order):
            new_date = (post.get("next_date") or "").strip()
            order.moyee_portal_push_next_date(portal_user_id=request.env.user.id, next_date=new_date, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Next date updated successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/add_product",
            "/my/subscription/<int:order_id>/add_product",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_add_product(self, order_id, access_token=None, **post):
        def _do(order):
            product_id = int(post.get("product_id") or 0)
            qty = float(post.get("qty") or 0.0)
            mode = post.get("mode", "add")
            order.moyee_portal_add_product(
                portal_user_id=request.env.user.id,
                product_id=product_id,
                qty=qty,
                mode=mode,
                access_token=access_token,
            )

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Subscription updated successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/line/<int:line_id>/remove",
            "/my/subscription/<int:order_id>/line/<int:line_id>/remove",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_remove_line(self, order_id, line_id, access_token=None, **post):
        def _do(order):
            line = self._moyee_get_line_sudo(order, line_id)
            reason = (post.get("reason") or "").strip() or None
            line.action_moyee_soft_remove_portal(portal_user_id=request.env.user.id, reason=reason, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Product removed from subscription.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/line/<int:line_id>/edit_product",
            "/my/subscription/<int:order_id>/line/<int:line_id>/edit_product",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_edit_line_product(self, order_id, line_id, access_token=None, **post):
        def _do(order):
            template_id = int(post.get("coffee_type") or 0)
            grind = (post.get("grind") or "").strip()
            weight = (post.get("weight") or "").strip()
            qty = post.get("qty")
            order.moyee_portal_edit_line_product(
                portal_user_id=request.env.user.id,
                line_id=line_id,
                template_id=template_id,
                grind=grind,
                weight=weight,
                qty=qty,
                access_token=access_token,
            )

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Product updated successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/line/<int:line_id>/update_qty",
            "/my/subscription/<int:order_id>/line/<int:line_id>/update_qty",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_update_line_qty(self, order_id, line_id, access_token=None, **post):
        def _do(order):
            qty = float(post.get("qty") or 0.0)
            order.moyee_portal_update_line_qty(
                portal_user_id=request.env.user.id,
                line_id=line_id,
                qty=qty,
                access_token=access_token,
            )

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Quantity updated successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/pause",
            "/my/subscription/<int:order_id>/pause",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_pause_subscription(self, order_id, access_token=None, **post):
        def _do(order):
            pause_until_date = post.get("pause_until_date")
            order.moyee_portal_pause(portal_user_id=request.env.user.id, pause_until_date=pause_until_date, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Subscription paused successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/skip_delivery",
            "/my/subscription/<int:order_id>/skip_delivery",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_skip_delivery(self, order_id, access_token=None, **post):
        def _do(order):
            order.moyee_portal_skip_delivery(portal_user_id=request.env.user.id, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Subscription delivery skipped successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/resume",
            "/my/subscription/<int:order_id>/resume",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_resume_subscription(self, order_id, access_token=None, **post):
        def _do(order):
            order.moyee_portal_resume(portal_user_id=request.env.user.id, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Subscription resumed successfully.")
        )

    @http.route(
        [
            "/my/subscriptions/<int:order_id>/cancel",
            "/my/subscription/<int:order_id>/cancel",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_cancel_subscription(self, order_id, access_token=None, **post):
        def _do(order):
            reason = post.get("reason")
            order.moyee_portal_close(portal_user_id=request.env.user.id, reason=reason, access_token=access_token)

        return self._moyee_run_post_action(
            order_id, access_token, _do, _("Subscription cancelled successfully.")
        )

    @http.route(
        [
            "/my/orders/<int:order_id>/reorder",
        ],
        type="http",
        auth="public",
        website=True,
        methods=["POST"],
        csrf=True,
    )
    def moyee_order_reorder(self, order_id, access_token=None, **post):
        try:
            order = self._moyee_get_order_sudo(
                order_id, access_token=access_token, require_subscription=False, check_state=False
            )
        except UserError as e:
            return self._moyee_redirect_back(None, error=str(e), access_token=access_token)

        if order.state not in ("sale", "done"):
            return self._moyee_redirect_back(order, error=_("Only confirmed orders can be reordered."), access_token=access_token)

        website_company = getattr(request, "website", False) and request.website.company_id
        if website_company and order.company_id and order.company_id.id != website_company.id:
            return self._moyee_redirect_back(order, error=_("This order belongs to a different store."), access_token=access_token)

        if hasattr(request.website, "sale_get_order"):
            lines = order.order_line.filtered(
                lambda l: not l.display_type
                and l.product_id
                and l.product_id.sale_ok
                and not l.x_moyee_is_removed
                and float(l.product_uom_qty or 0.0) > 0.0
                and not l._moyee_is_delivery_line()
                and float(l.price_unit or 0.0) >= 0.0
            )
            if not lines:
                return self._moyee_redirect_back(
                    order, error=_("None of the products from this order are currently available to reorder."), access_token=access_token
                )
            try:
                with request.env.cr.savepoint():
                    cart = request.website.sale_get_order(force_create=True)
                    for line in lines:
                        cart._cart_update(
                            product_id=line.product_id.id,
                            add_qty=line.product_uom_qty,
                        )
            except (UserError, ValidationError) as e:
                return self._moyee_redirect_back(order, error=str(e), access_token=access_token)
            return request.redirect("/shop/checkout")

        return request.redirect("/my/home")
