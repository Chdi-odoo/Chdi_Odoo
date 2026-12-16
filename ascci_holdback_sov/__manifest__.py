{
    'name': 'ASCCI Holdback & Schedule of Values',
    'version': '20.0.1.0.0',
    'summary': 'Schedule of Values, construction holdback with retained taxes, holdback release '
               'and progress-billing invoices for ASCCI',
    'description': """
Schedule of Values (SOV) and construction holdback for All Systems Communications Contracting Inc.

* Schedule of Values per sales order: lines by specification category and cost type,
  original contract vs. approved change orders.
* Progress billing by "% complete to date" or "$ this period".
* Progress invoices with a negative holdback line on a Retention Receivable account that
  carries the same sales tax (tax is charged on the net amount only).
* Holdback release invoices (button, wizard, or automatic when retention is set to 0%).
* Holdback ledger with per-invoice history, and a Progress Billing Invoice PDF.
""",
    'category': 'Sales/Sales',
    'author': 'Chdi-odoo',
    'website': 'https://github.com/Chdi-odoo/Chdi_Odoo',
    'license': 'OEEL-1',
    'depends': [
        'sale_management',
        'account_accountant',
        'project',
        'sale_project',
        'l10n_ca',
    ],
    'data': [
        'security/ir.access.csv',
        'data/ascci_holdback_sov_data.xml',
        'data/ascci_holdback_sov_sample_data.xml',
        'report/progress_billing_report.xml',
        'wizard/holdback_release_wizard_views.xml',
        'views/sov_category_views.xml',
        'views/sov_views.xml',
        'views/sov_change_order_views.xml',
        'views/account_move_views.xml',
        'views/sale_order_views.xml',
        'views/project_project_views.xml',
        'views/product_template_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
    ],
    'application': True,
    'installable': True,
}
