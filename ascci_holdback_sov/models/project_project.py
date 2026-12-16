from odoo import api, fields, models


class ProjectProject(models.Model):
    _inherit = 'project.project'

    ascci_sov_ids = fields.One2many('ascci.sov', 'project_id', string="Schedules of Values")
    ascci_sov_count = fields.Integer(compute='_compute_ascci_sov_count', string="SOV Count")

    @api.depends('ascci_sov_ids')
    def _compute_ascci_sov_count(self):
        for project in self:
            project.ascci_sov_count = len(project.ascci_sov_ids)

    def action_ascci_view_sov(self):
        self.ensure_one()
        if len(self.ascci_sov_ids) == 1:
            return self.ascci_sov_ids._get_form_action()
        action = self.env['ir.actions.actions']._for_xml_id('ascci_holdback_sov.action_ascci_sov')
        action['domain'] = [('project_id', '=', self.id)]
        return action
