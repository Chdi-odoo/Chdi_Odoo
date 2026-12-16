from odoo import api, fields, models
from odoo.exceptions import UserError


class AscciSovChangeOrder(models.Model):
    _name = 'ascci.sov.change.order'
    _description = 'Schedule of Values Approved Change Order'
    _order = 'sov_id, approval_date, id'
    _check_company_auto = True

    sov_id = fields.Many2one(
        'ascci.sov', string="Schedule of Values", required=True, index=True, ondelete='cascade')
    name = fields.Char(string="CO Reference", required=True)
    description = fields.Char()
    approval_date = fields.Date(string="Approval Date", required=True, default=fields.Date.context_today)
    retention_percent = fields.Float(
        string="CO Holdback %", digits=(5, 2),
        help="Holdback withheld on this change order. Set 0 when the general contractor waives "
             "holdback; that also releases any holdback already retained on this change order.")
    company_id = fields.Many2one(related='sov_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='sov_id.currency_id', store=True)
    sale_order_id = fields.Many2one(related='sov_id.sale_order_id', string="Sales Order")
    partner_id = fields.Many2one(related='sov_id.partner_id', string="Customer")
    line_ids = fields.One2many('ascci.sov.line', 'change_order_id', string="Lines")
    amount = fields.Monetary(string="CO Value", compute='_compute_amounts', store=True)
    amount_billed = fields.Monetary(string="Billed to Date", compute='_compute_amounts', store=True)
    holdback_retained = fields.Monetary(compute='_compute_holdback', string="Holdback Retained")
    holdback_released = fields.Monetary(compute='_compute_holdback', string="Holdback Released")
    holdback_balance = fields.Monetary(compute='_compute_holdback', string="Holdback Balance")

    _name_sov_unique = models.Constraint(
        'unique(sov_id, name)', 'Change order references must be unique per Schedule of Values.')
    _retention_range = models.Constraint(
        'CHECK(retention_percent >= 0 AND retention_percent <= 100)',
        'The change order holdback % must be between 0 and 100.')

    @api.depends('line_ids.scheduled_value', 'line_ids.previous_billed')
    def _compute_amounts(self):
        for co in self:
            co.amount = sum(co.line_ids.mapped('scheduled_value'))
            co.amount_billed = sum(co.line_ids.mapped('previous_billed'))

    @api.depends(
        'sov_id.holdback_line_ids.ascci_holdback_retained',
        'sov_id.holdback_line_ids.ascci_holdback_released',
        'sov_id.holdback_line_ids.parent_state')
    def _compute_holdback(self):
        for co in self:
            ledger = co.sov_id.holdback_line_ids.filtered(
                lambda l: l.ascci_change_order_id == co and l.parent_state != 'cancel')
            co.holdback_retained = sum(ledger.mapped('ascci_holdback_retained'))
            co.holdback_released = sum(ledger.mapped('ascci_holdback_released'))
            co.holdback_balance = co.holdback_retained - co.holdback_released

    def _compute_display_name(self):
        for co in self:
            co.display_name = f"{co.name} - {co.description}" if co.description else co.name

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'retention_percent' not in vals and vals.get('sov_id'):
                vals['retention_percent'] = self.env['ascci.sov'].browse(vals['sov_id']).retention_percent
        return super().create(vals_list)

    def write(self, vals):
        res = super().write(vals)
        if 'retention_percent' in vals and not vals['retention_percent']:
            # Holdback waived on this change order: release what was retained (idempotent).
            for co in self:
                co.sov_id._auto_release_holdback(include_original=False, change_orders=co)
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_billed(self):
        if self.line_ids.invoice_line_ids.filtered(lambda l: l.parent_state != 'cancel'):
            raise UserError(self.env._("You cannot delete a change order that has been invoiced."))
