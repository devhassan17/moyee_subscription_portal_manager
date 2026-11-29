from odoo import _, models


class AccountMove(models.Model):
    _inherit = "account.move"

    def _get_moyee_portal_invoice_status(self):
        self.ensure_one()
        state = self.payment_state or ''
        if state in ('paid', 'invoicing_legacy'):
            return {'label': _('Paid'), 'class': 'moyee-status-delivered'}
        if state == 'in_payment':
            return {'label': _('Incasso in progress'), 'class': 'moyee-status-upcoming'}
        if state == 'partial':
            return {'label': _('Partially paid'), 'class': 'moyee-status-upcoming'}
        if state == 'reversed':
            return {'label': _('Reversed'), 'class': 'moyee-status-processing'}
        return {'label': _('Not paid'), 'class': 'moyee-status-cancelled'}
