# Chdi_Odoo

Custom Odoo add-ons by Chdi-odoo.

## Layout

This repository holds custom modules only. It is meant to sit next to the
Odoo core and Enterprise sources:

```
~/odoo/
├── Chdi_Odoo/    # this repo: custom add-ons
├── odoo/         # Odoo Community source (branch 20.0)
├── enterprise/   # Odoo Enterprise source (branch 20.0)
└── odoo.conf     # local server configuration
```

Each add-on is a folder at the top level of this repository containing a
`__manifest__.py`.

## Running locally

```
~/odoo/venv/bin/python ~/odoo/odoo/odoo-bin -c ~/odoo/odoo.conf
```

Then open http://localhost:8069.
