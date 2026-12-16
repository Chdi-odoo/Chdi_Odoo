from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ascci_retention_account_id = fields.Many2one(
        related='company_id.ascci_retention_account_id',
        readonly=False,
    )
