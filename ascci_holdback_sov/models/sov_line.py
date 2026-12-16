from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

from .product_template import COST_TYPES
from .sov import COST_TYPE_BUCKET


class AscciSovLine(models.Model):
    _name = 'ascci.sov.line'
    _description = 'Schedule of Values Line'
    _order = 'sov_id, sequence, id'
    _check_company_auto = True

    sov_id = fields.Many2one(
        'ascci.sov', string="Schedule of Values", required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related='sov_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='sov_id.currency_id', store=True)
    category_id = fields.Many2one('ascci.sov.category', string="Category", index=True)
    name = fields.Char(string="Description", required=True)
    cost_type = fields.Selection(COST_TYPES, string="Cost Type", required=True, default='material')
    change_order_id = fields.Many2one(
        'ascci.sov.change.order', string="Change Order", index='btree_not_null', ondelete='cascade')
    origin = fields.Selection(
        [('original', 'Original Contract'), ('change_order', 'Approved Change Order')],
        string="Contract Origin", compute='_compute_origin', store=True,
        help="Set a Change Order on the line to make it a change-order line.")
    product_id = fields.Many2one('product.product', string="Product", check_company=True)
    sale_line_id = fields.Many2one(
        'sale.order.line', string="Sales Order Line", index='btree_not_null', ondelete='set null')
    tax_ids = fields.Many2many(
        'account.tax', string="Taxes", compute='_compute_tax_ids', store=True, readonly=False,
        check_company=True, domain=[('type_tax_use', '=', 'sale')])

    scheduled_value = fields.Monetary(string="Scheduled Value")
    invoice_line_ids = fields.One2many(
        'account.move.line', 'ascci_sov_line_id', string="Invoice Lines", readonly=True)
    previous_billed = fields.Monetary(
        string="Previously Billed", compute='_compute_previous_billed', store=True,
        help="Gross amount billed on non-cancelled invoices.")
    amount_this_period = fields.Monetary(
        string="This Period", help="Gross amount to bill on the next progress invoice.")
    billed_to_date = fields.Monetary(
        string="Billed to Date", compute='_compute_progress', store=True)
    percent_complete = fields.Float(
        string="% Complete", compute='_compute_percent_complete', inverse='_inverse_percent_complete',
        store=True, digits=(5, 2), help="Percent complete to date. Typing it sets This Period.")
    balance_to_finish = fields.Monetary(
        string="Balance to Finish", compute='_compute_progress', store=True)
    retention_percent = fields.Float(
        string="Holdback %", compute='_compute_retention_percent', store=True, digits=(5, 2),
        help="Holdback applied to this line: the SOV % for original-contract lines, the change "
             "order % for change-order lines, 0 when the cost type is outside the holdback scope.")
    holdback_this_period = fields.Monetary(
        string="Holdback This Period", compute='_compute_holdback_this_period')

    _scheduled_value_positive = models.Constraint(
        'CHECK(scheduled_value >= 0)', 'The scheduled value cannot be negative.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._drop_rounded_percent(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._drop_rounded_percent(vals)
        return super().write(vals)

    @staticmethod
    def _drop_rounded_percent(vals):
        # The form sends both fields after an onchange; the dollar amount is exact while the
        # percentage is rounded to 2 decimals, so the amount wins.
        if 'amount_this_period' in vals and 'percent_complete' in vals:
            vals.pop('percent_complete')

    @api.depends('change_order_id')
    def _compute_origin(self):
        for line in self:
            line.origin = 'change_order' if line.change_order_id else 'original'

    @api.depends('sale_line_id', 'product_id')
    def _compute_tax_ids(self):
        for line in self:
            if line.sale_line_id:
                line.tax_ids = line.sale_line_id.tax_ids
            elif line.product_id:
                company = line.company_id or self.env.company
                taxes = line.product_id.taxes_id._filter_taxes_by_company(company)
                line.tax_ids = line.sov_id.sale_order_id.fiscal_position_id.map_tax(taxes)
            elif not line.tax_ids:
                company = line.company_id or self.env.company
                line.tax_ids = line.sov_id.sale_order_id.fiscal_position_id.map_tax(
                    company.account_sale_tax_id)

    @api.depends('invoice_line_ids.price_subtotal', 'invoice_line_ids.parent_state')
    def _compute_previous_billed(self):
        for line in self:
            line.previous_billed = sum(
                line.invoice_line_ids.filtered(lambda l: l.parent_state != 'cancel').mapped('price_subtotal'))

    @api.depends('scheduled_value', 'previous_billed', 'amount_this_period')
    def _compute_progress(self):
        for line in self:
            line.billed_to_date = line.previous_billed + line.amount_this_period
            line.balance_to_finish = line.scheduled_value - line.billed_to_date

    # Separate method: a field with an inverse protects every field of its compute method
    # during write, which would leave billed_to_date/balance_to_finish stale.
    @api.depends('scheduled_value', 'previous_billed', 'amount_this_period')
    def _compute_percent_complete(self):
        for line in self:
            to_date = line.previous_billed + line.amount_this_period
            line.percent_complete = to_date / line.scheduled_value * 100.0 if line.scheduled_value else 0.0

    def _inverse_percent_complete(self):
        for line in self:
            target = line.currency_id.round(line.scheduled_value * line.percent_complete / 100.0)
            line.amount_this_period = target - line.previous_billed

    @api.onchange('percent_complete')
    def _onchange_percent_complete(self):
        for line in self:
            if not line.scheduled_value:
                continue
            # This onchange also fires when the percentage is merely recomputed from a typed
            # dollar amount (rounded to 2 decimals); only act on a percentage typed by the user.
            current = (line.previous_billed + line.amount_this_period) / line.scheduled_value * 100.0
            if float_compare(current, line.percent_complete, precision_digits=2) == 0:
                continue
            target = line.currency_id.round(line.scheduled_value * line.percent_complete / 100.0)
            line.amount_this_period = target - line.previous_billed

    @api.depends(
        'cost_type', 'change_order_id.retention_percent', 'sov_id.retention_percent',
        'sov_id.holdback_scope')
    def _compute_retention_percent(self):
        for line in self:
            scope = line.sov_id.holdback_scope
            eligible = scope == 'both' or COST_TYPE_BUCKET.get(line.cost_type) == scope
            if not eligible:
                line.retention_percent = 0.0
            elif line.change_order_id:
                line.retention_percent = line.change_order_id.retention_percent
            else:
                line.retention_percent = line.sov_id.retention_percent

    @api.depends('amount_this_period', 'retention_percent')
    def _compute_holdback_this_period(self):
        for line in self:
            line.holdback_this_period = line.currency_id.round(
                line.amount_this_period * line.retention_percent / 100.0) if line.currency_id else 0.0

    @api.onchange('sale_line_id')
    def _onchange_sale_line_id(self):
        sol = self.sale_line_id
        if sol:
            self.product_id = sol.product_id
            self.name = self.name or sol.name
            if not self.scheduled_value:
                self.scheduled_value = sol.price_subtotal
            if sol.product_id.ascci_cost_type:
                self.cost_type = sol.product_id.ascci_cost_type

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id.ascci_cost_type:
            self.cost_type = self.product_id.ascci_cost_type
        if self.product_id and not self.name:
            self.name = self.product_id.display_name

    @api.constrains('amount_this_period', 'scheduled_value')
    def _check_billing_amounts(self):
        for line in self:
            currency = line.currency_id
            to_date = line.previous_billed + line.amount_this_period
            if currency.compare_amounts(to_date, line.scheduled_value) > 0:
                raise ValidationError(self.env._(
                    "Line \"%(line)s\": billed to date (%(to_date)s) cannot exceed its scheduled "
                    "value (%(scheduled)s).",
                    line=line.name, to_date=to_date, scheduled=line.scheduled_value))
            if currency.compare_amounts(to_date, 0.0) < 0:
                raise ValidationError(self.env._(
                    "Line \"%(line)s\": billed to date cannot be negative.", line=line.name))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_billed(self):
        if self.invoice_line_ids.filtered(lambda l: l.parent_state != 'cancel'):
            raise UserError(self.env._("You cannot delete a Schedule of Values line that has been invoiced."))

    def _get_invoice_label(self):
        self.ensure_one()
        cost_type = dict(self._fields['cost_type']._description_selection(self.env)).get(self.cost_type)
        parts = []
        if self.change_order_id:
            parts.append(f"[{self.change_order_id.name}]")
        if self.category_id:
            parts.append(f"{self.category_id.name} -")
        parts.append(self.name)
        parts.append(f"({cost_type})")
        return ' '.join(parts)

    def _get_income_account(self, fiscal_position):
        self.ensure_one()
        account = self.env['account.account']
        company = self.company_id
        if self.product_id:
            account = self.product_id.product_tmpl_id.with_company(company).get_product_accounts(
                fiscal_pos=fiscal_position)['income']
        if not account:
            account = fiscal_position.map_account(company.income_account_id)
        if not account:
            raise UserError(self.env._(
                "No income account found for line \"%(line)s\". Set one on the product or the company.",
                line=self.name))
        return account
