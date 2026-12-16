from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    ascci_retention_account_id = fields.Many2one(
        'account.account',
        string="Retention Receivable Account",
        check_company=True,
        domain=[('account_type', 'in', ('asset_current', 'asset_non_current'))],
        help="Account used for the holdback (retention) lines of progress invoices and holdback "
             "release invoices created from a Schedule of Values.",
    )
