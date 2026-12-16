from odoo import api, fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    ascci_sov_id = fields.Many2one(
        'ascci.sov', string="Schedule of Values", copy=False, readonly=True, index='btree_not_null',
        ondelete='restrict')
    ascci_invoice_type = fields.Selection(
        [('progress', 'Progress Billing'), ('release', 'Holdback Release')],
        string="SOV Invoice Type", copy=False, readonly=True)

    # Snapshot of the contract figures when the invoice was created (reprints stay accurate).
    ascci_original_contract = fields.Monetary(string="Original Contract Sum", copy=False, readonly=True)
    ascci_change_orders = fields.Monetary(string="Approved Change Orders", copy=False, readonly=True)
    ascci_revised_contract = fields.Monetary(string="Revised Total Contract Value", copy=False, readonly=True)
    ascci_previously_invoiced = fields.Monetary(string="Previously Invoiced Amount", copy=False, readonly=True)
    ascci_current_gross = fields.Monetary(string="Current Gross Progress Billing", copy=False, readonly=True)
    ascci_holdback_this_period = fields.Monetary(
        string="Holdback Retained This Period", copy=False, readonly=True)
    ascci_holdback_percent_label = fields.Char(string="Holdback %", copy=False, readonly=True)
    ascci_net_this_period = fields.Monetary(
        string="Net Amount Due (before tax)", copy=False, readonly=True)
    ascci_holdback_to_date = fields.Monetary(
        string="Cumulative Holdback Retained to Date", copy=False, readonly=True)
    ascci_holdback_released_to_date = fields.Monetary(
        string="Holdback Released to Date", copy=False, readonly=True)
    ascci_holdback_released_this_invoice = fields.Monetary(
        string="Holdback Released This Invoice", copy=False, readonly=True)
    ascci_holdback_balance = fields.Monetary(
        string="Holdback Balance Outstanding", copy=False, readonly=True)
    ascci_balance_to_finish = fields.Monetary(
        string="Contract Balance to Finish", copy=False, readonly=True)
    ascci_snapshot_lines = fields.Json(string="SOV Snapshot Lines", copy=False, readonly=True)

    def action_ascci_print_progress_billing(self):
        return self.env.ref('ascci_holdback_sov.action_report_progress_billing').report_action(self)


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    ascci_sov_id = fields.Many2one(
        'ascci.sov', string="Schedule of Values", copy=False, index='btree_not_null', ondelete='set null')
    ascci_sov_line_id = fields.Many2one(
        'ascci.sov.line', string="SOV Line", copy=False, index='btree_not_null', ondelete='set null')
    ascci_change_order_id = fields.Many2one(
        'ascci.sov.change.order', string="Change Order", copy=False, index='btree_not_null',
        ondelete='set null')
    ascci_holdback_type = fields.Selection(
        [('retained', 'Retained'), ('released', 'Released')], string="Holdback", copy=False)
    ascci_retention_percent = fields.Float(string="Holdback %", copy=False, digits=(5, 2))
    ascci_holdback_retained = fields.Monetary(
        string="Retained", compute='_compute_ascci_holdback', store=True,
        currency_field='currency_id')
    ascci_holdback_released = fields.Monetary(
        string="Released", compute='_compute_ascci_holdback', store=True,
        currency_field='currency_id')
    ascci_holdback_tax = fields.Monetary(
        string="Tax on Holdback", compute='_compute_ascci_holdback', store=True,
        currency_field='currency_id',
        help="Sales tax on the held-back amount: deferred on retention, charged on release.")

    @api.depends('ascci_holdback_type', 'price_subtotal', 'price_total')
    def _compute_ascci_holdback(self):
        for line in self:
            retained = released = tax = 0.0
            if line.ascci_holdback_type == 'retained':
                retained = -line.price_subtotal
                tax = -(line.price_total - line.price_subtotal)
            elif line.ascci_holdback_type == 'released':
                released = line.price_subtotal
                tax = line.price_total - line.price_subtotal
            line.ascci_holdback_retained = retained
            line.ascci_holdback_released = released
            line.ascci_holdback_tax = tax
