from odoo import fields, models


class AscciSovCategory(models.Model):
    _name = 'ascci.sov.category'
    _description = 'Schedule of Values Specification Category'
    _order = 'sequence, name, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(help="Specification section or short code, e.g. 27 52 23.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text()

    _name_unique = models.Constraint('unique(name)', 'A specification category with this name already exists.')
