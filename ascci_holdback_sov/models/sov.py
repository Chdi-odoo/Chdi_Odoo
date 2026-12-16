from collections import defaultdict

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools.misc import formatLang

HOLDBACK_SCOPES = [
    ('labor', 'Labor only'),
    ('material', 'Materials only'),
    ('both', 'Both'),
]

# Which holdback "bucket" each cost type belongs to. Travel/LOA (living-out allowance) and
# Subcontract are services supplied on site, so they follow Labor. See README.
COST_TYPE_BUCKET = {
    'material': 'material',
    'labor': 'labor',
    'travel': 'labor',
    'subcontract': 'labor',
}


def format_percent(value):
    """10.0 -> '10', 7.5 -> '7.5'"""
    return ('%.2f' % (value or 0.0)).rstrip('0').rstrip('.')


class AscciSov(models.Model):
    _name = 'ascci.sov'
    _description = 'Schedule of Values'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char(
        string="Reference", required=True, copy=False, readonly=True, index='trigram',
        default=lambda self: self.env._('New'))
    sale_order_id = fields.Many2one(
        'sale.order', string="Sales Order", required=True, index=True, ondelete='restrict',
        tracking=True, domain=[('state', '!=', 'cancel')])
    partner_id = fields.Many2one(related='sale_order_id.partner_id', store=True, string="Customer")
    company_id = fields.Many2one(related='sale_order_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='sale_order_id.currency_id', store=True)
    project_id = fields.Many2one(
        'project.project', string="Project", tracking=True, check_company=True,
        index='btree_not_null')
    retention_percent = fields.Float(
        string="Holdback %", default=10.0, digits=(5, 2), tracking=True,
        help="Holdback (retention) withheld on eligible Original Contract lines. Change orders "
             "carry their own holdback %. Setting it to 0 (substantial completion) automatically "
             "creates a release invoice for the original-contract holdback not yet released.")
    holdback_scope = fields.Selection(
        HOLDBACK_SCOPES, string="Holdback Applies To", default='both', required=True, tracking=True,
        help="Labor only: Labor, Travel/LOA and Subcontract lines.\n"
             "Materials only: Material lines.\n"
             "Both: every line.")
    billing_date = fields.Date(
        string="Next Invoice Date", default=fields.Date.context_today,
        help="Invoice date used by the next progress or holdback release invoice "
             "(e.g. the period cutoff, March 31).")
    note = fields.Html(string="Notes")

    line_ids = fields.One2many('ascci.sov.line', 'sov_id', string="Lines", copy=True)
    change_order_ids = fields.One2many('ascci.sov.change.order', 'sov_id', string="Change Orders")
    invoice_ids = fields.One2many('account.move', 'ascci_sov_id', string="Invoices", readonly=True)
    invoice_count = fields.Integer(compute='_compute_invoice_count')
    holdback_line_ids = fields.One2many(
        'account.move.line', 'ascci_sov_id', string="Holdback Ledger", readonly=True,
        domain=[('ascci_holdback_type', '!=', False)])

    amount_original = fields.Monetary(
        string="Original Contract Sum", compute='_compute_amounts', store=True)
    amount_change_orders = fields.Monetary(
        string="Approved Change Orders", compute='_compute_amounts', store=True)
    amount_contract = fields.Monetary(
        string="Revised Contract Value", compute='_compute_amounts', store=True)
    amount_previously_billed = fields.Monetary(
        string="Billed on Invoices", compute='_compute_amounts', store=True,
        help="Gross progress billing on all non-cancelled invoices of this SOV.")
    amount_this_period = fields.Monetary(
        string="This Period", compute='_compute_amounts', store=True)
    amount_billed_to_date = fields.Monetary(
        string="Billed to Date (incl. this period)", compute='_compute_amounts', store=True)
    amount_balance_to_finish = fields.Monetary(
        string="Balance to Finish", compute='_compute_amounts', store=True)
    percent_complete = fields.Float(
        string="% Complete", compute='_compute_amounts', store=True, digits=(5, 2))
    holdback_retained = fields.Monetary(
        string="Holdback Retained to Date", compute='_compute_amounts', store=True)
    holdback_released = fields.Monetary(
        string="Holdback Released", compute='_compute_amounts', store=True)
    holdback_balance = fields.Monetary(
        string="Holdback Balance", compute='_compute_amounts', store=True,
        help="Holdback retained and not yet released (pre-tax).")
    holdback_this_period = fields.Monetary(
        string="Holdback This Period", compute='_compute_holdback_this_period')
    state = fields.Selection(
        [('draft', 'Not Billed'), ('in_progress', 'In Progress'), ('done', 'Completed')],
        string="Status", compute='_compute_state', store=True, tracking=True)

    _sale_order_unique = models.Constraint(
        'unique(sale_order_id)', 'A sales order can only have one Schedule of Values.')
    _retention_range = models.Constraint(
        'CHECK(retention_percent >= 0 AND retention_percent <= 100)',
        'The holdback % must be between 0 and 100.')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.depends('invoice_ids')
    def _compute_invoice_count(self):
        for sov in self:
            sov.invoice_count = len(sov.invoice_ids)

    @api.depends(
        'line_ids.scheduled_value', 'line_ids.origin', 'line_ids.previous_billed',
        'line_ids.amount_this_period',
        'holdback_line_ids.ascci_holdback_retained', 'holdback_line_ids.ascci_holdback_released',
        'holdback_line_ids.parent_state')
    def _compute_amounts(self):
        for sov in self:
            original = sov.line_ids.filtered(lambda l: l.origin == 'original')
            change = sov.line_ids - original
            sov.amount_original = sum(original.mapped('scheduled_value'))
            sov.amount_change_orders = sum(change.mapped('scheduled_value'))
            sov.amount_contract = sov.amount_original + sov.amount_change_orders
            sov.amount_previously_billed = sum(sov.line_ids.mapped('previous_billed'))
            sov.amount_this_period = sum(sov.line_ids.mapped('amount_this_period'))
            sov.amount_billed_to_date = sov.amount_previously_billed + sov.amount_this_period
            sov.amount_balance_to_finish = sov.amount_contract - sov.amount_billed_to_date
            sov.percent_complete = (
                sov.amount_billed_to_date / sov.amount_contract * 100.0 if sov.amount_contract else 0.0)
            ledger = sov.holdback_line_ids.filtered(lambda l: l.parent_state != 'cancel')
            sov.holdback_retained = sum(ledger.mapped('ascci_holdback_retained'))
            sov.holdback_released = sum(ledger.mapped('ascci_holdback_released'))
            sov.holdback_balance = sov.holdback_retained - sov.holdback_released

    @api.depends('line_ids.holdback_this_period')
    def _compute_holdback_this_period(self):
        for sov in self:
            sov.holdback_this_period = sum(
                amount for _key, amount in sov._get_holdback_groups(sov.line_ids).items())

    @api.depends('invoice_ids.state', 'amount_contract', 'amount_previously_billed', 'holdback_balance')
    def _compute_state(self):
        for sov in self:
            cur = sov.currency_id or sov.env.company.currency_id
            if not sov.invoice_ids.filtered(lambda m: m.state != 'cancel'):
                sov.state = 'draft'
            elif (sov.amount_contract
                  and cur.is_zero(sov.amount_contract - sov.amount_previously_billed)
                  and cur.is_zero(sov.holdback_balance)):
                sov.state = 'done'
            else:
                sov.state = 'in_progress'

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', self.env._('New')) == self.env._('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ascci.sov') or self.env._('New')
            if not vals.get('project_id') and vals.get('sale_order_id'):
                order = self.env['sale.order'].browse(vals['sale_order_id'])
                vals['project_id'] = order.project_id.id
        return super().create(vals_list)

    def write(self, vals):
        res = super().write(vals)
        if 'retention_percent' in vals and not vals['retention_percent']:
            # Substantial completion: release the original-contract holdback (idempotent).
            for sov in self:
                sov._auto_release_holdback(include_original=True)
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_invoiced(self):
        if self.invoice_ids:
            raise UserError(self.env._(
                "You cannot delete a Schedule of Values that already has invoices."))

    def _compute_display_name(self):
        for sov in self:
            sov.display_name = (
                f"{sov.name} - {sov.sale_order_id.name}" if sov.sale_order_id else sov.name)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_fiscal_position(self):
        self.ensure_one()
        order = self.sale_order_id
        return order.fiscal_position_id or order.fiscal_position_id._get_fiscal_position(
            order.partner_invoice_id)

    def _get_retention_account(self):
        account = self.company_id.ascci_retention_account_id
        if not account:
            raise UserError(self.env._(
                "Set a Retention Receivable account for %(company)s in "
                "Accounting > Configuration > Settings > Default Accounts.",
                company=self.company_id.name))
        return account

    def _get_holdback_groups(self, lines):
        """Holdback for the given lines' "this period" amounts.

        Grouped by (change order, holdback %, mapped taxes) so that each group becomes one
        holdback invoice line carrying the same taxes as the gross lines it applies to.
        :return: {(change_order, percent, taxes): rounded holdback amount}
        """
        self.ensure_one()
        fpos = self._get_fiscal_position()
        bases = defaultdict(float)
        for line in lines:
            if not line.retention_percent or line.currency_id.is_zero(line.amount_this_period):
                continue
            taxes = fpos.map_tax(line.tax_ids)
            bases[(line.change_order_id, line.retention_percent, taxes)] += line.amount_this_period
        currency = self.currency_id
        result = {}
        for key, base in bases.items():
            amount = currency.round(base * key[1] / 100.0)
            if not currency.is_zero(amount):
                result[key] = amount
        return result

    def _get_holdback_outstanding(self, include_original=True, change_orders=None):
        """Holdback retained and not released yet, from the holdback ledger.

        Draft and posted invoices count, cancelled ones do not: that makes release
        idempotent (a second call finds nothing left to release).
        :return: {(change_order, account, taxes): amount}
        """
        self.ensure_one()
        change_orders = change_orders or self.env['ascci.sov.change.order']
        result = defaultdict(float)
        for aml in self.holdback_line_ids.filtered(lambda l: l.parent_state != 'cancel'):
            co = aml.ascci_change_order_id
            if (co and co not in change_orders) or (not co and not include_original):
                continue
            # retained lines are negative on the invoice, released lines positive
            result[(co, aml.account_id, aml.tax_ids)] -= aml.price_subtotal
        currency = self.currency_id
        return {key: currency.round(amount) for key, amount in result.items()
                if currency.compare_amounts(amount, 0.0) > 0}

    def _prepare_snapshot_lines(self):
        self.ensure_one()
        cost_types = dict(self.env['ascci.sov.line']._fields['cost_type']._description_selection(self.env))
        return [{
            'category': line.category_id.name or '',
            'reference': line.change_order_id.name or '',
            'name': line.name,
            'cost_type': cost_types.get(line.cost_type, ''),
            'scheduled': line.scheduled_value,
            'previous': line.previous_billed,
            'this_period': line.amount_this_period,
            'to_date': line.billed_to_date,
            'percent': line.percent_complete,
            'balance': line.balance_to_finish,
        } for line in self.line_ids]

    def _prepare_invoice_values(self, invoice_date):
        self.ensure_one()
        order = self.sale_order_id.with_company(self.company_id)
        vals = order._prepare_invoice()
        vals.pop('transaction_ids', None)
        vals.update({
            'invoice_date': invoice_date or self.billing_date or fields.Date.context_today(self),
            'ascci_sov_id': self.id,
        })
        return vals

    def _action_open_invoice(self, moves):
        action = self.env['ir.actions.actions']._for_xml_id('account.action_move_out_invoice_type')
        if len(moves) == 1:
            action.update({
                'views': [(self.env.ref('account.view_move_form').id, 'form')],
                'res_id': moves.id,
            })
        else:
            action['domain'] = [('id', 'in', moves.ids)]
        action['context'] = {'default_move_type': 'out_invoice'}
        return action

    # ------------------------------------------------------------------
    # Progress invoice
    # ------------------------------------------------------------------

    def _create_progress_invoice(self, invoice_date=None):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: not l.currency_id.is_zero(l.amount_this_period))
        if not lines:
            raise UserError(self.env._(
                "Enter a \"% Complete\" or a \"This Period\" amount on at least one line "
                "before creating a progress invoice."))
        lines._check_billing_amounts()
        holdback_groups = self._get_holdback_groups(lines)
        if holdback_groups:
            retention_account = self._get_retention_account()
        fpos = self._get_fiscal_position()

        invoice_lines = []
        for line in lines:
            invoice_lines.append(Command.create({
                'name': line._get_invoice_label(),
                'product_id': line.product_id.id,
                'quantity': 1.0,
                'price_unit': line.amount_this_period,
                'account_id': line._get_income_account(fpos).id,
                'tax_ids': [Command.set(fpos.map_tax(line.tax_ids).ids)],
                'ascci_sov_id': self.id,
                'ascci_sov_line_id': line.id,
                'ascci_change_order_id': line.change_order_id.id,
            }))
        for (co, percent, taxes), amount in holdback_groups.items():
            invoice_lines.append(Command.create({
                'name': self.env._(
                    "Holdback retained %(percent)s%% - %(scope)s",
                    percent=format_percent(percent),
                    scope=co.display_name if co else self.env._("Original Contract")),
                'quantity': 1.0,
                'price_unit': -amount,
                'account_id': retention_account.id,
                'tax_ids': [Command.set(taxes.ids)],
                'ascci_sov_id': self.id,
                'ascci_change_order_id': co.id,
                'ascci_holdback_type': 'retained',
                'ascci_retention_percent': percent,
            }))

        gross = sum(lines.mapped('amount_this_period'))
        holdback = sum(holdback_groups.values())
        percents = sorted({key[1] for key in holdback_groups}, reverse=True)
        vals = self._prepare_invoice_values(invoice_date)
        vals.update({
            'ascci_invoice_type': 'progress',
            'ascci_original_contract': self.amount_original,
            'ascci_change_orders': self.amount_change_orders,
            'ascci_revised_contract': self.amount_contract,
            'ascci_previously_invoiced': self.amount_previously_billed,
            'ascci_current_gross': gross,
            'ascci_holdback_this_period': holdback,
            'ascci_holdback_percent_label': (
                ' / '.join(f'{format_percent(p)}%' for p in percents) if percents else '0%'),
            'ascci_net_this_period': gross - holdback,
            'ascci_holdback_to_date': self.holdback_retained + holdback,
            'ascci_holdback_released_to_date': self.holdback_released,
            'ascci_holdback_released_this_invoice': 0.0,
            'ascci_holdback_balance': self.holdback_balance + holdback,
            'ascci_balance_to_finish': self.amount_contract - self.amount_previously_billed - gross,
            'ascci_snapshot_lines': self._prepare_snapshot_lines(),
            'invoice_line_ids': invoice_lines,
        })
        move = self.env['account.move'].create(vals)
        # Reset the period inputs: the amounts are now "previously billed".
        lines.write({'amount_this_period': 0.0})
        self.message_post(body=Markup(self.env._(
            "Progress invoice %(move)s created: gross %(gross)s, holdback %(holdback)s.")) % {
                'move': move._get_html_link(),
                'gross': self._fmt(gross),
                'holdback': self._fmt(holdback),
            })
        return move

    def _fmt(self, amount):
        return formatLang(self.env, amount, currency_obj=self.currency_id)

    def action_create_progress_invoice(self):
        self.ensure_one()
        return self._action_open_invoice(self._create_progress_invoice())

    # ------------------------------------------------------------------
    # Holdback release
    # ------------------------------------------------------------------

    def _create_holdback_release(self, include_original=True, change_orders=None, release_date=None,
                                 raise_if_nothing=True):
        self.ensure_one()
        outstanding = self._get_holdback_outstanding(include_original, change_orders)
        if not outstanding:
            if raise_if_nothing:
                raise UserError(self.env._("There is no holdback left to release for this selection."))
            return self.env['account.move']

        invoice_lines = []
        for (co, account, taxes), amount in sorted(
                outstanding.items(), key=lambda item: (item[0][0].id or 0, item[0][1].id)):
            invoice_lines.append(Command.create({
                'name': self.env._(
                    "Holdback release - %(scope)s",
                    scope=co.display_name if co else self.env._("Original Contract")),
                'quantity': 1.0,
                'price_unit': amount,
                'account_id': account.id,
                'tax_ids': [Command.set(taxes.ids)],
                'ascci_sov_id': self.id,
                'ascci_change_order_id': co.id,
                'ascci_holdback_type': 'released',
                'ascci_retention_percent': co.retention_percent if co else self.retention_percent,
            }))
        released = sum(outstanding.values())
        vals = self._prepare_invoice_values(release_date)
        vals.update({
            'ascci_invoice_type': 'release',
            'ascci_original_contract': self.amount_original,
            'ascci_change_orders': self.amount_change_orders,
            'ascci_revised_contract': self.amount_contract,
            'ascci_previously_invoiced': self.amount_previously_billed,
            'ascci_current_gross': 0.0,
            'ascci_holdback_this_period': 0.0,
            'ascci_holdback_percent_label': '',
            'ascci_net_this_period': 0.0,
            'ascci_holdback_to_date': self.holdback_retained,
            'ascci_holdback_released_to_date': self.holdback_released + released,
            'ascci_holdback_released_this_invoice': released,
            'ascci_holdback_balance': self.holdback_balance - released,
            'ascci_balance_to_finish': self.amount_contract - self.amount_previously_billed,
            'ascci_snapshot_lines': self._prepare_snapshot_lines(),
            'invoice_line_ids': invoice_lines,
        })
        move = self.env['account.move'].create(vals)
        self.message_post(body=Markup(self.env._(
            "Holdback release invoice %(move)s created for %(amount)s (before tax).")) % {
                'move': move._get_html_link(),
                'amount': self._fmt(released),
            })
        return move

    def _auto_release_holdback(self, include_original=True, change_orders=None):
        """Called when a holdback % is set to 0. Creates nothing if nothing is outstanding."""
        self.ensure_one()
        move = self._create_holdback_release(
            include_original=include_original, change_orders=change_orders,
            raise_if_nothing=False)
        if move:
            self.message_post(body=self.env._(
                "Holdback set to 0%: the release invoice was created automatically."))
        return move

    def action_open_release_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Release Holdback"),
            'res_model': 'ascci.holdback.release.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_sov_id': self.id},
        }

    # ------------------------------------------------------------------
    # Smart buttons
    # ------------------------------------------------------------------

    def _get_form_action(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Schedule of Values"),
            'res_model': 'ascci.sov',
            'view_mode': 'form',
            'res_id': self.id,
        }

    def action_view_invoices(self):
        self.ensure_one()
        action = self._action_open_invoice(self.invoice_ids)
        if len(self.invoice_ids) != 1:
            action['domain'] = [('ascci_sov_id', '=', self.id)]
        return action

    def action_view_holdback_ledger(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('ascci_holdback_sov.action_holdback_ledger')
        action['domain'] = [('ascci_sov_id', '=', self.id), ('ascci_holdback_type', '!=', False)]
        action['context'] = {}
        return action
