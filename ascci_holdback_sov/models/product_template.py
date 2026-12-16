from odoo import fields, models

COST_TYPES = [
    ('material', 'Material'),
    ('labor', 'Labor'),
    ('travel', 'Travel/LOA'),
    ('subcontract', 'Subcontract'),
]


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    ascci_cost_type = fields.Selection(
        COST_TYPES,
        string="SOV Cost Type",
        help="Default cost type of Schedule of Values lines created from sales order lines "
             "selling this product.",
    )
