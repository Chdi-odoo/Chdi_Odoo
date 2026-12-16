import logging

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, TransactionCase, tagged

_logger = logging.getLogger(__name__)


@tagged('post_install', '-at_install')
class TestHoldbackSov(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        ontario = cls.env.ref('base.state_ca_on')
        if cls.company.state_id != ontario:
            cls.company.write({'state_id': ontario.id, 'country_id': cls.env.ref('base.ca').id})
        cls.hst13 = cls.env['account.tax'].search([
            ('company_id', '=', cls.company.id), ('type_tax_use', '=', 'sale'),
            ('amount_type', '=', 'percent'), ('amount', '=', 13.0)], limit=1)
        assert cls.hst13, "Ontario HST 13% sale tax (l10n_ca) is required"
        cls.retention_account = cls.company.ascci_retention_account_id
        assert cls.retention_account, "The module data must set the Retention Receivable account"

        cls.partner = cls.env['res.partner'].create({
            'name': 'Test GC Ontario Inc.',
            'is_company': True,
            'city': 'Ottawa',
            'state_id': ontario.id,
            'country_id': cls.env.ref('base.ca').id,
        })
        product_vals = {'type': 'service', 'invoice_policy': 'delivery', 'taxes_id': [Command.set(cls.hst13.ids)]}
        cls.product_material = cls.env['product.product'].create(
            dict(product_vals, name='Test Material', ascci_cost_type='material'))
        cls.product_labor = cls.env['product.product'].create(
            dict(product_vals, name='Test Labor', ascci_cost_type='labor'))
        Category = cls.env['ascci.sov.category']
        cls.cat_nc = Category.create({'name': 'Test Nurse Call'})
        cls.cat_pa = Category.create({'name': 'Test PA'})
        cls.cat_sec = Category.create({'name': 'Test Security'})

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _create_contract(self, with_co=True, retention=10.0, scope='both'):
        """$100,000 original contract (+ optional $20,000 CO) with its SOV."""
        lines = [
            (self.cat_nc, self.product_material, 20000.0),
            (self.cat_nc, self.product_labor, 15000.0),
            (self.cat_pa, self.product_material, 15000.0),
            (self.cat_pa, self.product_labor, 10000.0),
            (self.cat_sec, self.product_material, 25000.0),
            (self.cat_sec, self.product_labor, 15000.0),
        ]
        if with_co:
            lines.append((self.cat_nc, self.product_labor, 20000.0))
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'order_line': [Command.create({
                'product_id': product.id, 'name': f'{cat.name} {product.name}',
                'product_uom_qty': 1, 'price_unit': price,
            }) for cat, product, price in lines],
        })
        order.action_confirm()
        order.action_ascci_create_sov()
        sov = order.ascci_sov_id
        sov.write({'retention_percent': retention, 'holdback_scope': scope})
        for sov_line, (cat, _product, _price) in zip(sov.line_ids.sorted('id'), lines):
            sov_line.category_id = cat
        co = self.env['ascci.sov.change.order']
        if with_co:
            co = co.create({
                'sov_id': sov.id, 'name': 'CO-001', 'description': 'Extra stations',
                'approval_date': '2026-02-15', 'retention_percent': 10.0,
            })
            sov.line_ids.sorted('id')[-1].change_order_id = co
        return order, sov, co

    def _bill_original_percent(self, sov, percent):
        for line in sov.line_ids.filtered(lambda l: l.origin == 'original'):
            line.percent_complete = percent

    def _retention_balance(self, moves):
        lines = moves.line_ids.filtered(lambda l: l.account_id == self.retention_account)
        return sum(lines.mapped('debit')) - sum(lines.mapped('credit'))

    def _log_invoice(self, label, move):
        _logger.info(
            "ASCCI %s %s: untaxed=%.2f tax=%.2f total=%.2f holdback_retained=%.2f holdback_released=%.2f",
            label, move.name, move.amount_untaxed, move.amount_tax, move.amount_total,
            move.ascci_holdback_this_period, move.ascci_holdback_released_this_invoice)

    def _run_original_billings(self, sov):
        invoices = self.env['account.move']
        for percent, date in ((60, '2026-01-31'), (85, '2026-03-31'), (100, '2026-05-31')):
            self._bill_original_percent(sov, percent)
            move = sov._create_progress_invoice(invoice_date=fields.Date.from_string(date))
            move.action_post()
            invoices |= move
        return invoices

    # ------------------------------------------------------------------
    # tests
    # ------------------------------------------------------------------

    def test_01_progress_billing_and_release_scenario(self):
        order, sov, co = self._create_contract()
        self.assertEqual(sov.amount_original, 100000.0)
        self.assertEqual(sov.amount_change_orders, 20000.0)
        self.assertEqual(sov.amount_contract, 120000.0)

        # Invoice 1: $60,000 gross, 10% holdback = $6,000, HST on $54,000
        self._bill_original_percent(sov, 60)
        self.assertEqual(sov.amount_this_period, 60000.0)
        self.assertEqual(sov.holdback_this_period, 6000.0)
        inv1 = sov._create_progress_invoice(invoice_date=fields.Date.from_string('2026-01-31'))
        inv1.action_post()
        self._log_invoice('invoice 1', inv1)
        self.assertEqual(inv1.move_type, 'out_invoice')
        self.assertEqual(inv1.invoice_origin, order.name)
        self.assertEqual(inv1.ascci_sov_id, sov)
        self.assertAlmostEqual(inv1.ascci_holdback_this_period, 6000.0)
        self.assertAlmostEqual(inv1.amount_untaxed, 54000.0)
        self.assertAlmostEqual(inv1.amount_tax, 7020.0)  # 13% of 54,000
        self.assertAlmostEqual(inv1.amount_total, 61020.0)
        holdback_line = inv1.invoice_line_ids.filtered(lambda l: l.ascci_holdback_type == 'retained')
        self.assertEqual(len(holdback_line), 1)
        self.assertEqual(holdback_line.account_id, self.retention_account)
        self.assertEqual(holdback_line.tax_ids, self.hst13, "holdback line must carry the same tax")
        self.assertAlmostEqual(holdback_line.price_subtotal, -6000.0)
        # journal items: Retention Receivable debited 6,000; income credited 60,000; HST 7,020
        retention_amls = inv1.line_ids.filtered(lambda l: l.account_id == self.retention_account)
        self.assertAlmostEqual(sum(retention_amls.mapped('debit')), 6000.0)
        self.assertAlmostEqual(sum(retention_amls.mapped('credit')), 0.0)
        income = inv1.line_ids.filtered(lambda l: l.display_type == 'product' and not l.ascci_holdback_type)
        self.assertAlmostEqual(sum(income.mapped('credit')), 60000.0)
        tax_amls = inv1.line_ids.filtered(lambda l: l.display_type == 'tax')
        self.assertAlmostEqual(sum(tax_amls.mapped('credit')) - sum(tax_amls.mapped('debit')), 7020.0)
        receivable = inv1.line_ids.filtered(lambda l: l.display_type == 'payment_term')
        self.assertAlmostEqual(sum(receivable.mapped('debit')), 61020.0)
        # inputs reset, cumulative updated
        self.assertFalse(any(sov.line_ids.mapped('amount_this_period')))
        self.assertAlmostEqual(sov.amount_previously_billed, 60000.0)
        self.assertAlmostEqual(sov.holdback_retained, 6000.0)
        self.assertEqual(sov.state, 'in_progress')

        # Invoice 2: $25,000 gross (85% to date), holdback $2,500
        self._bill_original_percent(sov, 85)
        self.assertAlmostEqual(sov.amount_this_period, 25000.0)
        inv2 = sov._create_progress_invoice(invoice_date=fields.Date.from_string('2026-03-31'))
        inv2.action_post()
        self._log_invoice('invoice 2', inv2)
        self.assertAlmostEqual(inv2.ascci_holdback_this_period, 2500.0)
        self.assertAlmostEqual(inv2.amount_untaxed, 22500.0)
        self.assertAlmostEqual(inv2.amount_tax, 2925.0)
        self.assertAlmostEqual(inv2.amount_total, 25425.0)
        # snapshot for the PDF
        self.assertAlmostEqual(inv2.ascci_original_contract, 100000.0)
        self.assertAlmostEqual(inv2.ascci_change_orders, 20000.0)
        self.assertAlmostEqual(inv2.ascci_revised_contract, 120000.0)
        self.assertAlmostEqual(inv2.ascci_previously_invoiced, 60000.0)
        self.assertAlmostEqual(inv2.ascci_current_gross, 25000.0)
        self.assertAlmostEqual(inv2.ascci_net_this_period, 22500.0)
        self.assertAlmostEqual(inv2.ascci_holdback_to_date, 8500.0)
        self.assertEqual(inv2.ascci_holdback_percent_label, '10%')

        # Invoice 3: $15,000 gross (100%), holdback $1,500
        self._bill_original_percent(sov, 100)
        inv3 = sov._create_progress_invoice(invoice_date=fields.Date.from_string('2026-05-31'))
        inv3.action_post()
        self._log_invoice('invoice 3', inv3)
        self.assertAlmostEqual(inv3.ascci_holdback_this_period, 1500.0)
        self.assertAlmostEqual(inv3.amount_untaxed, 13500.0)
        self.assertAlmostEqual(inv3.amount_tax, 1755.0)
        self.assertAlmostEqual(inv3.amount_total, 15255.0)
        self.assertAlmostEqual(inv3.ascci_holdback_to_date, 10000.0)

        # cumulative figures
        self.assertAlmostEqual(sov.amount_previously_billed, 100000.0)
        self.assertAlmostEqual(sov.holdback_retained, 10000.0)
        self.assertAlmostEqual(sov.holdback_released, 0.0)
        self.assertAlmostEqual(sov.holdback_balance, 10000.0)
        self.assertAlmostEqual(sov.amount_balance_to_finish, 20000.0)  # the CO remains
        self.assertAlmostEqual(self._retention_balance(inv1 | inv2 | inv3), 10000.0)
        # period cutoff: holdback retained as of March 31
        ledger = self.env['account.move.line'].search([
            ('ascci_sov_id', '=', sov.id), ('ascci_holdback_type', '=', 'retained'),
            ('parent_state', '=', 'posted'), ('date', '<=', '2026-03-31')])
        self.assertAlmostEqual(sum(ledger.mapped('ascci_holdback_retained')), 8500.0)
        self.assertAlmostEqual(sum(ledger.mapped('ascci_holdback_tax')), 1105.0)

        # Holdback release via the wizard: $10,000 + 13% HST
        wizard = self.env['ascci.holdback.release.wizard'].with_context(default_sov_id=sov.id).create({
            'release_date': '2026-07-15',
        })
        self.assertAlmostEqual(wizard.amount_original, 10000.0)
        self.assertAlmostEqual(wizard.amount_total, 10000.0)
        action = wizard.action_release()
        release = self.env['account.move'].browse(action['res_id'])
        release.action_post()
        self._log_invoice('release', release)
        self.assertEqual(release.ascci_invoice_type, 'release')
        self.assertAlmostEqual(release.amount_untaxed, 10000.0)
        self.assertAlmostEqual(release.amount_tax, 1300.0)
        self.assertAlmostEqual(release.amount_total, 11300.0)
        release_line = release.invoice_line_ids
        self.assertEqual(len(release_line), 1)
        self.assertEqual(release_line.account_id, self.retention_account)
        self.assertEqual(release_line.tax_ids, self.hst13)
        self.assertAlmostEqual(sum(release.line_ids.filtered(
            lambda l: l.account_id == self.retention_account).mapped('credit')), 10000.0)
        self.assertAlmostEqual(sov.holdback_released, 10000.0)
        self.assertAlmostEqual(sov.holdback_balance, 0.0)
        self.assertAlmostEqual(self._retention_balance(inv1 | inv2 | inv3 | release), 0.0)
        # tax deferred on the holdback (1,300) is charged on the release
        self.assertAlmostEqual(
            sum((inv1 | inv2 | inv3 | release).mapped('amount_tax')), 13000.0)
        # nothing left: a second release is refused
        with self.assertRaises(UserError):
            sov._create_holdback_release()

        # Linked to the sales order without touching standard invoiced quantities
        self.assertEqual(order.invoice_ids, inv1 | inv2 | inv3 | release)
        self.assertEqual(order.invoice_count, 4)
        self.assertFalse(any(order.order_line.mapped('qty_invoiced')))

        # CO billed afterwards with holdback waived (0%)
        co.retention_percent = 0.0
        self.assertEqual(len(sov.invoice_ids), 4, "nothing retained on the CO: no release invoice")
        co_line = sov.line_ids.filtered(lambda l: l.change_order_id == co)
        self.assertEqual(co_line.retention_percent, 0.0)
        co_line.amount_this_period = 20000.0
        inv_co = sov._create_progress_invoice(invoice_date=fields.Date.from_string('2026-08-31'))
        inv_co.action_post()
        self._log_invoice('CO-001 (waived)', inv_co)
        self.assertFalse(inv_co.invoice_line_ids.filtered('ascci_holdback_type'))
        self.assertAlmostEqual(inv_co.ascci_holdback_this_period, 0.0)
        self.assertAlmostEqual(inv_co.amount_untaxed, 20000.0)
        self.assertAlmostEqual(inv_co.amount_tax, 2600.0)
        self.assertAlmostEqual(inv_co.amount_total, 22600.0)
        self.assertAlmostEqual(sov.amount_balance_to_finish, 0.0)
        self.assertEqual(sov.state, 'done')

    def test_02_zero_retention_triggers_single_release(self):
        _order, sov, _co = self._create_contract(with_co=False)
        self._run_original_billings(sov)
        self.assertAlmostEqual(sov.holdback_balance, 10000.0)
        count = len(sov.invoice_ids)

        sov.retention_percent = 0.0   # substantial completion
        releases = sov.invoice_ids.filtered(lambda m: m.ascci_invoice_type == 'release')
        self.assertEqual(len(releases), 1)
        self.assertEqual(len(sov.invoice_ids), count + 1)
        self.assertAlmostEqual(releases.amount_untaxed, 10000.0)
        self.assertAlmostEqual(releases.amount_tax, 1300.0)
        self.assertAlmostEqual(sov.holdback_balance, 0.0)

        # idempotent: saving 0% again, or going back and forth, creates no duplicate
        sov.retention_percent = 0.0
        sov.write({'retention_percent': 10.0})
        sov.write({'retention_percent': 0.0})
        self.assertEqual(len(sov.invoice_ids.filtered(lambda m: m.ascci_invoice_type == 'release')), 1)

        # the draft release counts: posting it changes nothing either
        releases.action_post()
        sov.write({'retention_percent': 0.0})
        self.assertEqual(len(sov.invoice_ids), count + 1)

        # cancelling the release puts the holdback back, and a new release becomes possible
        releases.button_draft()
        releases.button_cancel()
        self.assertAlmostEqual(sov.holdback_balance, 10000.0)
        sov.write({'retention_percent': 0.0})
        self.assertEqual(len(sov.invoice_ids.filtered(
            lambda m: m.ascci_invoice_type == 'release' and m.state != 'cancel')), 1)

    def test_03_change_order_waiver_releases_only_that_co(self):
        _order, sov, co = self._create_contract()
        self._bill_original_percent(sov, 50)
        co_line = sov.line_ids.filtered(lambda l: l.change_order_id == co)
        co_line.amount_this_period = 10000.0
        inv = sov._create_progress_invoice(invoice_date=fields.Date.from_string('2026-04-30'))
        holdback_lines = inv.invoice_line_ids.filtered(lambda l: l.ascci_holdback_type == 'retained')
        self.assertEqual(len(holdback_lines), 2, "one holdback line for the contract, one for CO-001")
        self.assertAlmostEqual(inv.ascci_holdback_this_period, 6000.0)  # 5,000 + 1,000

        co.retention_percent = 0.0   # GC waives holdback on the change order
        release = sov.invoice_ids.filtered(lambda m: m.ascci_invoice_type == 'release')
        self.assertEqual(len(release), 1)
        self.assertAlmostEqual(release.amount_untaxed, 1000.0)
        self.assertEqual(release.invoice_line_ids.ascci_change_order_id, co)
        self.assertAlmostEqual(co.holdback_balance, 0.0)
        self.assertAlmostEqual(sov.holdback_balance, 5000.0, "original-contract holdback untouched")
        co.retention_percent = 0.0
        self.assertEqual(len(sov.invoice_ids.filtered(lambda m: m.ascci_invoice_type == 'release')), 1)

        # next billing of the CO carries no holdback
        co_line.amount_this_period = 10000.0
        inv2 = sov._create_progress_invoice()
        self.assertFalse(inv2.invoice_line_ids.filtered('ascci_holdback_type'))

    def test_04_holdback_scope(self):
        _order, sov, _co = self._create_contract(with_co=False, scope='labor')
        materials = sov.line_ids.filtered(lambda l: l.cost_type == 'material')
        labor = sov.line_ids - materials
        self.assertTrue(all(r == 0.0 for r in materials.mapped('retention_percent')))
        self.assertTrue(all(r == 10.0 for r in labor.mapped('retention_percent')))
        self._bill_original_percent(sov, 100)
        inv = sov._create_progress_invoice()
        self.assertAlmostEqual(inv.ascci_holdback_this_period, 4000.0)  # 10% of 40,000 labor
        # Travel/LOA and Subcontract follow Labor
        line = sov.line_ids[:1]
        for cost_type, scope, expected in (('travel', 'labor', 10.0), ('subcontract', 'labor', 10.0),
                                           ('travel', 'material', 0.0), ('subcontract', 'both', 10.0)):
            sov.holdback_scope = scope
            line.cost_type = cost_type
            self.assertEqual(line.retention_percent, expected, f"{cost_type} / {scope}")

    def test_05_overbilling_and_inputs(self):
        _order, sov, _co = self._create_contract(with_co=False)
        line = sov.line_ids[0]
        with self.assertRaises(ValidationError):
            line.amount_this_period = line.scheduled_value + 1
        with self.assertRaises(UserError):
            sov._create_progress_invoice()   # nothing to bill
        line.percent_complete = 50.0
        self.assertAlmostEqual(line.amount_this_period, line.scheduled_value / 2)
        self.assertAlmostEqual(line.billed_to_date, line.scheduled_value / 2)
        self.assertAlmostEqual(line.balance_to_finish, line.scheduled_value / 2)
        line.amount_this_period = 1234.56
        self.assertAlmostEqual(line.percent_complete, 1234.56 / line.scheduled_value * 100, places=2)
        # both fields sent together (form save): the exact dollar amount wins
        line.write({'amount_this_period': 4321.09, 'percent_complete': 21.61})
        self.assertAlmostEqual(line.amount_this_period, 4321.09)

    def test_06_progress_billing_pdf(self):
        _order, sov, _co = self._create_contract()
        self._bill_original_percent(sov, 60)
        inv = sov._create_progress_invoice(invoice_date=fields.Date.from_string('2026-01-31'))
        inv.action_post()
        snapshot = inv.ascci_snapshot_lines[0]
        self.assertAlmostEqual(snapshot['this_period'], 12000.0)
        self.assertAlmostEqual(snapshot['to_date'], 12000.0)
        self.assertAlmostEqual(snapshot['balance'], 8000.0)
        report = self.env.ref('ascci_holdback_sov.action_report_progress_billing')
        content, _type = self.env['ir.actions.report']._render_qweb_pdf(report, inv.ids)
        html = content.decode() if isinstance(content, bytes) else content
        for label in ('Original Contract Sum', 'Approved Change Orders', 'Revised Total Contract Value',
                      'Previously Invoiced Amount', 'Current Gross Progress Billing',
                      'Less: Holdback Retained This Period', 'Net Amount Due This Invoice',
                      'Cumulative Holdback Retained to Date'):
            self.assertIn(label, html)
        for amount in ('100,000.00', '20,000.00', '120,000.00', '60,000.00', '6,000.00', '54,000.00',
                       '7,020.00', '61,020.00'):
            self.assertIn(amount, html)
        self.assertIn('(10%)', html)
        # release invoices render too
        sov.retention_percent = 0.0
        release = sov.invoice_ids.filtered(lambda m: m.ascci_invoice_type == 'release')
        content, _type = self.env['ir.actions.report']._render_qweb_pdf(report, release.ids)
        html = content.decode() if isinstance(content, bytes) else content
        self.assertIn('Holdback Released This Invoice', html)

    def test_07_form_inputs(self):
        """UI flow: type "% to Date" on one line and "This Period" on another, then save."""
        _order, sov, _co = self._create_contract(with_co=False)
        with Form(sov) as sov_form:
            with sov_form.line_ids.edit(0) as line_form:   # 20,000 material
                line_form.percent_complete = 60.0
                self.assertAlmostEqual(line_form.amount_this_period, 12000.0)
            with sov_form.line_ids.edit(1) as line_form:   # 15,000 labor
                line_form.amount_this_period = 4321.09
        lines = sov.line_ids.sorted('sequence')
        self.assertAlmostEqual(lines[0].amount_this_period, 12000.0)
        self.assertAlmostEqual(lines[0].billed_to_date, 12000.0)
        self.assertAlmostEqual(lines[1].amount_this_period, 4321.09)
        self.assertAlmostEqual(sov.amount_this_period, 16321.09)
        self.assertAlmostEqual(sov.holdback_this_period, 1632.11)
        action = sov.action_create_progress_invoice()
        inv = self.env['account.move'].browse(action['res_id'])
        self.assertAlmostEqual(inv.amount_untaxed, 16321.09 - 1632.11)
