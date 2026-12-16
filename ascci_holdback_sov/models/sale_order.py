from odoo import api, fields, models
from odoo.fields import Command


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    ascci_sov_ids = fields.One2many('ascci.sov', 'sale_order_id', string="Schedules of Values")
    ascci_sov_id = fields.Many2one(
        'ascci.sov', string="Schedule of Values", compute='_compute_ascci_sov_id',
        search='_search_ascci_sov_id')
    ascci_sov_line_ids = fields.One2many(
        related='ascci_sov_id.line_ids', string="SOV Lines", readonly=True)
    ascci_sov_amount_contract = fields.Monetary(
        related='ascci_sov_id.amount_contract', string="Revised Contract Value")
    ascci_sov_billed_to_date = fields.Monetary(
        related='ascci_sov_id.amount_previously_billed', string="Billed to Date")
    ascci_sov_balance_to_finish = fields.Monetary(
        related='ascci_sov_id.amount_balance_to_finish', string="Balance to Finish")
    ascci_sov_holdback_retained = fields.Monetary(
        related='ascci_sov_id.holdback_retained', string="Holdback Retained")
    ascci_sov_holdback_released = fields.Monetary(
        related='ascci_sov_id.holdback_released', string="Holdback Released")
    ascci_sov_holdback_balance = fields.Monetary(
        related='ascci_sov_id.holdback_balance', string="Holdback Balance")
    ascci_sov_retention_percent = fields.Float(
        related='ascci_sov_id.retention_percent', string="Holdback %")

    @api.depends('ascci_sov_ids')
    def _compute_ascci_sov_id(self):
        for order in self:
            order.ascci_sov_id = order.ascci_sov_ids[:1]

    def _search_ascci_sov_id(self, operator, value):
        return [('ascci_sov_ids', operator, value)]

    @api.depends('order_line.invoice_lines', 'ascci_sov_ids.invoice_ids')
    def _get_invoiced(self):
        # SOV invoices are not linked to the order lines (that would change the invoiced
        # quantities of standard invoicing), so add them here to show them on the order.
        super()._get_invoiced()
        for order in self:
            sov_invoices = order.ascci_sov_ids.invoice_ids
            if sov_invoices:
                invoices = order.invoice_ids | sov_invoices
                order.invoice_ids = invoices
                order.invoice_count = len(invoices)

    def action_ascci_create_sov(self):
        self.ensure_one()
        sov = self.ascci_sov_id
        if not sov:
            lines = []
            for sol in self.order_line.filtered(lambda l: not l.display_type and l.price_subtotal):
                lines.append(Command.create({
                    'sequence': sol.sequence,
                    'name': sol.name,
                    'product_id': sol.product_id.id,
                    'sale_line_id': sol.id,
                    'cost_type': sol.product_id.ascci_cost_type or 'material',
                    'scheduled_value': sol.price_subtotal,
                }))
            sov = self.env['ascci.sov'].create({'sale_order_id': self.id, 'line_ids': lines})
        return sov._get_form_action()

    def action_ascci_open_sov(self):
        self.ensure_one()
        return self.ascci_sov_id._get_form_action()

