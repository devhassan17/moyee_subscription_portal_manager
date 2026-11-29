# File: moyee_subscription_portal_manager/models/moyee_portal_brew_guide.py
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class MoyeePortalBrewGuide(models.Model):
    _name = "moyee.portal.brew.guide"
    _description = "Moyee Portal Brew Guide Block"
    _rec_name = "name"
    _order = "sequence, id"

    sequence = fields.Integer(string="Sequence", default=10)
    name = fields.Char(string="Method Name", required=True, translate=True)
    sub_info = fields.Char(string="Details (e.g. 3 min · 1:16)", required=True, translate=True)
    url = fields.Char(string="Guide Link URL", default="/shop")
    is_active = fields.Boolean(string="Active", default=True, index=True)
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        index=True,
        help="Leave empty to show this brew guide on all companies' portals.",
    )

    @api.constrains("url")
    def _check_safe_url(self):
        for rec in self:
            u = (rec.url or "").strip()
            if u and not (u == "#" or u.startswith("/") or u.startswith("http://") or u.startswith("https://")):
                raise ValidationError(_("Guide Link URL must start with '/', 'http://', or 'https://'."))
