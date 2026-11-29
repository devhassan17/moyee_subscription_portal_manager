import re
from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_HTML_TAG_RE = re.compile(r"<\s*(?:script|noscript|style|meta|link|iframe|div|span|img|!--)\b", re.IGNORECASE)
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def _format_script_code(code):
    if not code or not str(code).strip():
        return ""
    stripped = str(code).strip()
    # Wrap raw JavaScript (including code containing '<' comparisons) in <script>
    if not _HTML_TAG_RE.search(stripped):
        stripped = f'<script type="text/javascript">\n{stripped}\n</script>'
    return stripped


def _is_safe_portal_url(url):
    if not url:
        return True
    u = str(url).strip()
    return u == "#" or u.startswith("/") or u.startswith("http://") or u.startswith("https://")



class ResCompany(models.Model):
    _inherit = "res.company"

    moyee_enable_portal_manager = fields.Boolean(
        string="Enable Moyee Subscription Portal",
        default=True,
        help="If checked, the Moyee Subscription Portal manager features and redesigned /my/home page will be active for this company.",
    )
    moyee_enable_user_filter = fields.Boolean(
        string="Filter New Portal Home Page by Specific Subscription Customers",
        default=False,
        help="If checked, only the selected subscription customers will see the new Moyee Portal Home page (/my/home). Unselected users will see Odoo's default portal page.",
    )
    moyee_redesign_partner_ids = fields.Many2many(
        comodel_name="res.partner",
        relation="moyee_company_redesign_partner_rel",
        column1="company_id",
        column2="partner_id",
        string="Selected Subscription Customers",
        help="Select subscription customers/partners who will see the new Moyee Portal Home page (/my/home). Unselected users will see Odoo's default portal page.",
    )
    moyee_hidden_product_ids = fields.Many2many(
        comodel_name="product.product",
        relation="moyee_company_hidden_product_rel",
        column1="company_id",
        column2="product_id",
        string="Hidden Subscription Products on Portal",
        help="Select specific products that will be hidden from the customer subscription products view on the account portal (/my/home).",
    )

    # Frontend Custom Code & Data Layers
    moyee_enable_frontend_scripts = fields.Boolean(
        string="Enable Frontend Tracking Scripts",
        default=True,
        help="If checked, custom tracking scripts and data layers configured for this company will be injected into frontend website and portal pages.",
    )
    moyee_frontend_header_code = fields.Html(
        string="Frontend Header Code (JS / Tracking / Data Layers)",
        sanitize=False,
        help="JavaScript or tracking code (e.g. Google Tag Manager, DataLayers) to inject into the <head> of frontend website and portal pages.",
    )
    moyee_frontend_body_code = fields.Html(
        string="Frontend Body Code (JS / Tracking / Noscript)",
        sanitize=False,
        help="JavaScript or tracking code (e.g. Google Tag Manager noscript, body data layers) to inject inside the <body> of frontend website and portal pages.",
    )

    def get_moyee_frontend_header_code(self):
        self.ensure_one()
        self_sudo = self.sudo()
        if not getattr(self_sudo, "moyee_enable_frontend_scripts", True):
            return ""
        formatted = _format_script_code(self_sudo.moyee_frontend_header_code or "")
        return Markup(formatted) if formatted else ""

    def get_moyee_frontend_body_code(self):
        self.ensure_one()
        self_sudo = self.sudo()
        if not getattr(self_sudo, "moyee_enable_frontend_scripts", True):
            return ""
        formatted = _format_script_code(self_sudo.moyee_frontend_body_code or "")
        return Markup(formatted) if formatted else ""


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    moyee_enable_portal_manager = fields.Boolean(
        related="company_id.moyee_enable_portal_manager",
        readonly=False,
        string="Enable Moyee Subscription Portal",
        help="If checked, the Moyee Subscription Portal manager features and redesigned /my/home page will be active for this company.",
    )
    moyee_enable_frontend_scripts = fields.Boolean(
        related="company_id.moyee_enable_frontend_scripts",
        readonly=False,
        string="Enable Frontend Tracking Scripts",
        help="If checked, custom tracking scripts and data layers will be injected into frontend website and portal pages for this company.",
    )
    moyee_enable_user_filter = fields.Boolean(
        related="company_id.moyee_enable_user_filter",
        readonly=False,
        string="Filter New Portal Home Page by Specific Subscription Customers",
    )
    moyee_redesign_partner_ids = fields.Many2many(
        related="company_id.moyee_redesign_partner_ids",
        readonly=False,
        string="Selected Subscription Customers",
    )
    moyee_hidden_product_ids = fields.Many2many(
        related="company_id.moyee_hidden_product_ids",
        readonly=False,
        string="Hidden Subscription Products on Portal",
        help="Select specific products that will be hidden from the customer subscription products view on the account portal (/my/home).",
    )

    # Frontend Custom Code & Data Layers
    moyee_frontend_header_code = fields.Html(
        related="company_id.moyee_frontend_header_code",
        readonly=False,
        sanitize=False,
        string="Frontend Header Code (JS / Tracking / Data Layers)",
        help="JavaScript or tracking code (e.g. Google Tag Manager, DataLayers) to inject into the <head> of frontend website and portal pages.",
    )
    moyee_frontend_body_code = fields.Html(
        related="company_id.moyee_frontend_body_code",
        readonly=False,
        sanitize=False,
        string="Frontend Body Code (JS / Tracking / Noscript)",
        help="JavaScript or tracking code (e.g. Google Tag Manager noscript, body data layers) to inject inside the <body> of frontend website and portal pages.",
    )

    # Styling Overrides
    moyee_primary_color = fields.Char(
        string="Primary Color",
        config_parameter="moyee_subscription_portal_manager.primary_color",
        default="#E91E8C",
    )
    moyee_secondary_color = fields.Char(
        string="Secondary Color (Light Accent)",
        config_parameter="moyee_subscription_portal_manager.secondary_color",
        default="#FCE4F3",
    )
    moyee_font_family = fields.Selection(
        [
            ("Inter", "Inter"),
            ("Roboto", "Roboto"),
            ("Outfit", "Outfit"),
            ("Montserrat", "Montserrat"),
            ("Open Sans", "Open Sans"),
            ("system-ui", "System Default"),
        ],
        string="Font Family",
        config_parameter="moyee_subscription_portal_manager.font_family",
        default="system-ui",
    )

    # Visibility Controls (persisted via get_values/set_values with default=True)
    moyee_show_subscription = fields.Boolean(string="Show Subscription Section")
    moyee_show_overview = fields.Boolean(string="Show Overview Section")
    moyee_show_orders = fields.Boolean(string="Show Orders Section")
    moyee_show_invoices = fields.Boolean(string="Show Invoices Section")
    moyee_show_faq = fields.Boolean(string="Show FAQ Section")
    moyee_show_inspire = fields.Boolean(string="Show Inspire Section")
    moyee_show_taf = fields.Boolean(string="Show Tell a Friend Card")
    moyee_show_brew_guides = fields.Boolean(string="Show Brew Guides Section")

    # Sidebar Visibility Controls
    moyee_show_sidebar_profile = fields.Boolean(string="Show Profile Card")
    moyee_show_sidebar_upsell = fields.Boolean(string="Show Upsell Card (Non-Subscribers)")
    moyee_show_sidebar_support = fields.Boolean(string="Show Support Card")

    # Content Overrides
    moyee_upsell_cta_url = fields.Char(
        string="Upsell CTA URL",
        config_parameter="moyee_subscription_portal_manager.upsell_cta_url",
        default="/shop",
    )
    moyee_brew_guides_all_url = fields.Char(
        string="All Brew Guides URL",
        config_parameter="moyee_subscription_portal_manager.brew_guides_all_url",
        default="/shop",
    )
    moyee_support_email = fields.Char(
        string="Support Email",
        config_parameter="moyee_subscription_portal_manager.support_email",
        default="hello@moyeecoffee.com",
    )

    # Inspire Content Overrides
    moyee_inspire_eyebrow = fields.Char(
        string="Inspire Section Eyebrow",
        config_parameter="moyee_subscription_portal_manager.inspire_eyebrow",
        default="Do you know where your coffee comes from?",
    )
    moyee_inspire_title = fields.Char(
        string="Inspire Section Title",
        config_parameter="moyee_subscription_portal_manager.inspire_title",
        default="Your coffee comes from Ethiopia",
    )
    moyee_inspire_body = fields.Char(
        string="Inspire Section Body",
        config_parameter="moyee_subscription_portal_manager.inspire_body",
        default="Your Moyee coffee comes from small farmers in the Kaffa forest in Ethiopia. They receive a fair price — thanks to you.",
    )
    moyee_inspire_btn1_text = fields.Char(
        string="Inspire Section Button 1 Text",
        config_parameter="moyee_subscription_portal_manager.inspire_btn1_text",
        default="Read the story",
    )
    moyee_inspire_btn1_url = fields.Char(
        string="Inspire Section Button 1 URL",
        config_parameter="moyee_subscription_portal_manager.inspire_btn1_url",
        default="/radical-impact-coffee",
    )
    moyee_inspire_btn2_text = fields.Char(
        string="Inspire Section Button 2 Text",
        config_parameter="moyee_subscription_portal_manager.inspire_btn2_text",
        default="Browse our coffee",
    )
    moyee_inspire_btn2_url = fields.Char(
        string="Inspire Section Button 2 URL",
        config_parameter="moyee_subscription_portal_manager.inspire_btn2_url",
        default="/shop",
    )

    def get_values(self):
        res = super(ResConfigSettings, self).get_values()
        ICP = self.env["ir.config_parameter"].sudo()
        res.update(
            moyee_show_subscription=ICP.get_param("moyee_subscription_portal_manager.show_subscription", "True").lower() in ("true", "1", "yes"),
            moyee_show_overview=ICP.get_param("moyee_subscription_portal_manager.show_overview", "True").lower() in ("true", "1", "yes"),
            moyee_show_orders=ICP.get_param("moyee_subscription_portal_manager.show_orders", "True").lower() in ("true", "1", "yes"),
            moyee_show_invoices=ICP.get_param("moyee_subscription_portal_manager.show_invoices", "True").lower() in ("true", "1", "yes"),
            moyee_show_faq=ICP.get_param("moyee_subscription_portal_manager.show_faq", "True").lower() in ("true", "1", "yes"),
            moyee_show_inspire=ICP.get_param("moyee_subscription_portal_manager.show_inspire", "True").lower() in ("true", "1", "yes"),
            moyee_show_taf=ICP.get_param("moyee_subscription_portal_manager.show_taf", "True").lower() in ("true", "1", "yes"),
            moyee_show_brew_guides=ICP.get_param("moyee_subscription_portal_manager.show_brew_guides", "True").lower() in ("true", "1", "yes"),
            moyee_show_sidebar_profile=ICP.get_param("moyee_subscription_portal_manager.show_sidebar_profile", "True").lower() in ("true", "1", "yes"),
            moyee_show_sidebar_upsell=ICP.get_param("moyee_subscription_portal_manager.show_sidebar_upsell", "True").lower() in ("true", "1", "yes"),
            moyee_show_sidebar_support=ICP.get_param("moyee_subscription_portal_manager.show_sidebar_support", "True").lower() in ("true", "1", "yes"),
        )
        return res

    def set_values(self):
        for fname in ("moyee_primary_color", "moyee_secondary_color"):
            val = (self[fname] or "").strip()
            if val and not _HEX_COLOR_RE.match(val):
                raise ValidationError(_("Invalid hex color value for %s: %s (expected e.g. #E91E8C).") % (fname, val))
        for fname in ("moyee_upsell_cta_url", "moyee_brew_guides_all_url", "moyee_inspire_btn1_url", "moyee_inspire_btn2_url"):
            val = (self[fname] or "").strip()
            if val and not _is_safe_portal_url(val):
                raise ValidationError(_("URL for %s must start with /, http://, or https://.") % fname)

        super(ResConfigSettings, self).set_values()
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("moyee_subscription_portal_manager.show_subscription", str(self.moyee_show_subscription))
        ICP.set_param("moyee_subscription_portal_manager.show_overview", str(self.moyee_show_overview))
        ICP.set_param("moyee_subscription_portal_manager.show_orders", str(self.moyee_show_orders))
        ICP.set_param("moyee_subscription_portal_manager.show_invoices", str(self.moyee_show_invoices))
        ICP.set_param("moyee_subscription_portal_manager.show_faq", str(self.moyee_show_faq))
        ICP.set_param("moyee_subscription_portal_manager.show_inspire", str(self.moyee_show_inspire))
        ICP.set_param("moyee_subscription_portal_manager.show_taf", str(self.moyee_show_taf))
        ICP.set_param("moyee_subscription_portal_manager.show_brew_guides", str(self.moyee_show_brew_guides))
        ICP.set_param("moyee_subscription_portal_manager.show_sidebar_profile", str(self.moyee_show_sidebar_profile))
        ICP.set_param("moyee_subscription_portal_manager.show_sidebar_upsell", str(self.moyee_show_sidebar_upsell))
        ICP.set_param("moyee_subscription_portal_manager.show_sidebar_support", str(self.moyee_show_sidebar_support))
