from odoo import api, fields, models
from odoo.exceptions import UserError


class AscciHoldbackReleaseWizard(models.TransientModel):
    _name = 'ascci.holdback.release.wizard'
    _description = 'Release Holdback'

    sov_id = fields.Many2one('ascci.sov', string="Schedule of Values", required=True, readonly=True)
    currency_id = fields.Many2one(related='sov_id.currency_id')
    release_date = fields.Date(
        string="Invoice Date", required=True, default=fields.Date.context_today)
    release_original = fields.Boolean(string="Release Original Contract Holdback", default=True)
    available_change_order_ids = fields.Many2many(
        'ascci.sov.change.order', compute='_compute_outstanding', string="Change Orders with Holdback")
    change_order_ids = fields.Many2many(
        'ascci.sov.change.order', string="Release Change Orders",
        domain="[('id', 'in', available_change_order_ids)]")
    amount_original = fields.Monetary(
        compute='_compute_outstanding', string="Original Contract Holdback Outstanding")
    amount_change_orders = fields.Monetary(
        compute='_compute_outstanding', string="Selected Change Orders Holdback Outstanding")
    amount_total = fields.Monetary(compute='_compute_outstanding', string="Total to Release (before tax)")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        sov = self.env['ascci.sov'].browse(res.get('sov_id') or self.env.context.get('default_sov_id'))
        if sov and 'change_order_ids' in fields_list:
            outstanding = sov._get_holdback_outstanding(include_original=False, change_orders=sov.change_order_ids)
            res['change_order_ids'] = [(6, 0, list({key[0].id for key in outstanding}))]
        if sov and sov.billing_date and 'release_date' in fields_list:
            res['release_date'] = max(sov.billing_date, fields.Date.context_today(self))
        return res

    @api.depends('sov_id', 'release_original', 'change_order_ids')
    def _compute_outstanding(self):
        for wizard in self:
            sov = wizard.sov_id
            if not sov:
                wizard.available_change_order_ids = False
                wizard.amount_original = wizard.amount_change_orders = wizard.amount_total = 0.0
                continue
            original = sov._get_holdback_outstanding(include_original=True)
            all_cos = sov._get_holdback_outstanding(include_original=False, change_orders=sov.change_order_ids)
            selected = sov._get_holdback_outstanding(
                include_original=False, change_orders=wizard.change_order_ids._origin)
            wizard.available_change_order_ids = [(6, 0, list({key[0].id for key in all_cos}))]
            wizard.amount_original = sum(v for k, v in original.items() if not k[0])
            wizard.amount_change_orders = sum(selected.values())
            wizard.amount_total = (
                (wizard.amount_original if wizard.release_original else 0.0) + wizard.amount_change_orders)

    def action_release(self):
        self.ensure_one()
        if not self.release_original and not self.change_order_ids:
            raise UserError(self.env._("Select the original contract and/or change orders to release."))
        move = self.sov_id._create_holdback_release(
            include_original=self.release_original,
            change_orders=self.change_order_ids,
            release_date=self.release_date,
        )
        return self.sov_id._action_open_invoice(move)
