# ASCCI Holdback & Schedule of Values (`ascci_holdback_sov`)

Odoo 20 Enterprise module for **All Systems Communications Contracting Inc. (ASCCI)**: it bills
construction contracts by progress against a **Schedule of Values (SOV)**, withholds
**construction holdback** with the sales tax on the holdback deferred, releases the holdback with its
tax, and prints a **Progress Billing Invoice** PDF.

- Version `20.0.1.0.0`, license `OEEL-1`, author Chdi-odoo
- Depends on `sale_management`, `account_accountant`, `project`, `sale_project`, `l10n_ca`
- No Studio, no `x_studio_*` fields, no changes to Odoo core. Everything is `_inherit` or new models.

---

## 1. Business workflow

1. **Contract.** A sales order holds the contract: original scope plus approved change orders. The
   seed order `S00002` for *Maple Leaf General Contractors Ltd.* (Toronto, ON) is $100,000 original
   plus $20,000 for CO-001.
2. **Schedule of Values.** On the sales order, the **Schedule of Values** tab has a
   **Create Schedule of Values** button that builds one SOV line per order line. Each line has:
   - a specification **category** (Nurse Call, PA, Security; configurable);
   - a **cost type**: Material, Labor, Travel/LOA or Subcontract;
   - a **contract origin**: *Original Contract*, or *Approved Change Order* when the line is linked
     to a change order.

   Change orders (tab **Change Orders**) carry a reference, an approval date and their own
   **CO Holdback %**.
3. **SOV header.** It has the **Holdback %** (default 10) and **Holdback Applies To**
   (*Labor only*, *Materials only*, *Both*).
4. **Progress billing.** For each line the user types either **% to Date** or **This Period** ($).
   This is independent of stock receipts and timesheets. The SOV shows, per line and in total:
   - scheduled value;
   - previously billed;
   - this period;
   - billed to date;
   - % complete;
   - balance to finish;
   - holdback this period.
5. **Create Progress Invoice** creates a customer invoice for the period. It has:
   - gross lines on the income account, carrying the sale tax (13% HST);
   - one negative **"Holdback retained 10% - Original Contract"** line per scope (the original
     contract, each change order) and per tax. It goes on the **Retention Receivable** account
     and carries the **same tax**.

   Sales tax is therefore computed on the **net** amount, and the tax on the holdback is deferred
   to the release. The per-line inputs reset to 0 after invoicing.
6. **Holdback release.** You can release holdback in three ways:
   - **Release Holdback** opens a wizard to release the original contract and/or selected change
     orders;
   - setting the SOV **Holdback %** to **0** (substantial completion) automatically releases the
     original-contract holdback;
   - setting a change order's **CO Holdback %** to **0** (waived by the GC) releases that change
     order's holdback.

   Each creates a **Holdback Release** invoice with a positive line on Retention Receivable,
   with the deferred tax applied.
7. **Reporting.**
   - **Schedule of Values > Holdback Ledger** (also under **Accounting > Customers**) lists every
     retained and released amount by date, invoice, SOV and change order. Filter by date for a
     period cutoff such as March 31.
   - **Print Progress Billing** on the invoice prints the PDF.

There is no approval workflow: invoices are created as drafts and posted with the standard
**Confirm** button.

### Holdback scope and cost types

| Cost type | Bucket | Labor only | Materials only | Both |
|---|---|---|---|---|
| Material | Material | no holdback | holdback | holdback |
| Labor | Labor | holdback | no holdback | holdback |
| Travel/LOA | **Labor** | holdback | no holdback | holdback |
| Subcontract | **Labor** | holdback | no holdback | holdback |

**Travel/LOA** (living-out allowance) and **Subcontract** are services supplied on site, so they
follow **Labor**. The mapping is the `COST_TYPE_BUCKET` dictionary in `models/sov.py`; change it
there if ASCCI's contracts treat subcontracts differently.

The holdback % of a line is:
- the SOV **Holdback %** for original-contract lines;
- the **CO Holdback %** for change-order lines;
- 0 when the cost type is outside the scope.

Holdback is rounded to the cent per (scope, %, tax) group.

---

## 2. Accounting entries (worked example, Ontario HST 13%)

### Progress invoice 1: $60,000 gross (60% of the $100,000 original), 10% holdback

| Account | Debit | Credit |
|---|---:|---:|
| Accounts Receivable | 61,020.00 | |
| Retention Receivable (1215) | 6,000.00 | |
| Sales income (product income account) | | 60,000.00 |
| HST Received (13% x 54,000) | | 7,020.00 |
| **Total** | **67,020.00** | **67,020.00** |

The invoice shows an untaxed amount of 54,000.00, tax of 7,020.00 and a total of 61,020.00.

### The full scenario (figures from the unit test run)

| Invoice | Gross | Holdback | Untaxed | HST 13% | Total | Retention Receivable |
|---|---:|---:|---:|---:|---:|---:|
| Progress 1 (60%) | 60,000 | 6,000 | 54,000 | 7,020 | 61,020 | Dr 6,000 |
| Progress 2 (85%) | 25,000 | 2,500 | 22,500 | 2,925 | 25,425 | Dr 2,500 |
| Progress 3 (100%) | 15,000 | 1,500 | 13,500 | 1,755 | 15,255 | Dr 1,500 |
| Holdback release | - | -10,000 | 10,000 | 1,300 | 11,300 | Cr 10,000 |
| CO-001 (holdback waived, 0%) | 20,000 | 0 | 20,000 | 2,600 | 22,600 | - |

At the end, Retention Receivable nets to 0. HST billed on the original contract is
7,020 + 2,925 + 1,755 + 1,300 = **13,000**, exactly 13% of $100,000.

### Holdback release: $10,000

| Account | Debit | Credit |
|---|---:|---:|
| Accounts Receivable | 11,300.00 | |
| Retention Receivable (1215) | | 10,000.00 |
| HST Received (13% x 10,000) | | 1,300.00 |

---

## 3. Data model

### New models

**`ascci.sov.category`** (Specification Category)
- `name`, `code`, `sequence`, `active`, `description`
- name is unique

**`ascci.sov`** (Schedule of Values; mail thread and activities)
- `name` uses the sequence `SOV/%(year)s/####`.
- `sale_order_id` is unique: one SOV per sales order.
- Related fields: `partner_id`, `company_id`, `currency_id`.
- `project_id` defaults to the order's project.
- `retention_percent` (*Holdback %*, default 10, from 0 to 100) and `holdback_scope`
  (`labor` / `material` / `both`).
- `billing_date` (*Next Invoice Date*) is the invoice date used for the next invoice.
- `note`.
- `line_ids`, `change_order_ids`, `invoice_ids` (account.move), `invoice_count`.
- `holdback_line_ids`: the holdback journal items, i.e. the ledger.
- Stored totals: `amount_original`, `amount_change_orders`, `amount_contract`,
  `amount_previously_billed`, `amount_this_period`, `amount_billed_to_date`,
  `amount_balance_to_finish`, `percent_complete`, `holdback_retained`, `holdback_released`,
  `holdback_balance`.
- `holdback_this_period` (preview).
- `state` (`draft` Not Billed / `in_progress` / `done` Completed).

**`ascci.sov.line`** (SOV Line)
- `sov_id`, `sequence`, `category_id`, `name`, `cost_type`, `change_order_id`.
- `origin` is computed: `original` / `change_order`.
- `product_id`, `sale_line_id`, `tax_ids` (from the order line or the product, mapped by the
  fiscal position), `scheduled_value`.
- `invoice_line_ids` (account.move.line).
- `previous_billed` is computed from non-cancelled invoice lines.
- `amount_this_period` is an input.
- `percent_complete` is computed and has an inverse, so it is an input too.
- `billed_to_date`, `balance_to_finish`, `retention_percent`, `holdback_this_period`.
- Constraints: the scheduled value is at least 0, and billed to date stays between 0 and the
  scheduled value.

**`ascci.sov.change.order`** (Approved Change Order)
- `sov_id`, `name` (CO reference, unique per SOV), `description`, `approval_date`.
- `retention_percent` (*CO Holdback %*, defaults to the SOV %).
- `line_ids`, `amount`, `amount_billed`, `holdback_retained`, `holdback_released`,
  `holdback_balance`.

**`ascci.holdback.release.wizard`** (transient)
- `sov_id`, `release_date`, `release_original`, `change_order_ids`
- outstanding amounts: `amount_original`, `amount_change_orders`, `amount_total`

### Extended models

| Model | New fields |
|---|---|
| `res.company` | `ascci_retention_account_id` (Retention Receivable account) |
| `res.config.settings` | `ascci_retention_account_id` (related, under Accounting settings > Default Accounts) |
| `product.template` | `ascci_cost_type`: the default SOV cost type for lines created from order lines |
| `sale.order` | `ascci_sov_ids`, `ascci_sov_id`, `ascci_sov_line_ids` and summary related fields. `_get_invoiced` also adds SOV invoices to the order's **Invoices** smart button. |
| `project.project` | `ascci_sov_ids`, `ascci_sov_count`, and a **Schedule of Values** smart button |
| `account.move` | See the list below. |
| `account.move.line` | See the list below. |

**`account.move`** fields:
- `ascci_sov_id` and `ascci_invoice_type` (`progress` / `release`).
- The PDF snapshot, stored when the invoice is created:
  - `ascci_original_contract`
  - `ascci_change_orders`
  - `ascci_revised_contract`
  - `ascci_previously_invoiced`
  - `ascci_current_gross`
  - `ascci_holdback_this_period`
  - `ascci_holdback_percent_label`
  - `ascci_net_this_period`
  - `ascci_holdback_to_date`
  - `ascci_holdback_released_to_date`
  - `ascci_holdback_released_this_invoice`
  - `ascci_holdback_balance`
  - `ascci_balance_to_finish`
  - `ascci_snapshot_lines` (JSON copy of the SOV lines)

**`account.move.line`** fields:
- `ascci_sov_id`, `ascci_sov_line_id`, `ascci_change_order_id`.
- `ascci_holdback_type` (`retained` / `released`) and `ascci_retention_percent`.
- Stored computes: `ascci_holdback_retained`, `ascci_holdback_released`, `ascci_holdback_tax`.

### Design notes

- **One source of truth.** The billed-to-date figures and the holdback ledger are computed from
  the invoice lines themselves. Draft and posted invoices count; cancelled ones do not. Deleting
  or cancelling an SOV invoice therefore puts the amounts back automatically.
- **No double count, no duplicate release.** A release only takes the outstanding balance, which
  is retained minus released, with draft releases included. Setting 0% several times, or going
  10%, then 0%, then 0% again, creates at most one release.
- **Standard invoicing untouched.** SOV invoice lines are *not* linked to sales order lines, so
  `qty_invoiced` is unchanged. The link to the order is `invoice_origin`, plus the
  `_get_invoiced` override that lists the invoices on the order. The seed products use
  *Invoicing Policy = Delivered quantities* (service, manual delivery), so the order's
  standard **Create Invoice** has nothing to invoice.
- **PDF snapshot.** The figures and the SOV line table are frozen on the invoice when it is
  created. Reprints stay historically accurate even after later billings.

---

## 4. Configuration

1. **Retention Receivable account.** Go to **Accounting > Configuration > Settings > Default
   Accounts > Construction holdback**. The module data creates the account **1215 Retention
   Receivable** (Current Assets) for the main company and sets it as the default. Only current or
   non-current asset accounts are allowed: a receivable-type account would be confused with the
   invoice's payment line.
2. **Specification categories.** Go to **Schedule of Values > Configuration > Specification
   Categories**. Nurse Call, PA and Security are created by the module.
3. **Products.** Set **SOV Cost Type** on the product form, next to Category, so new SOV lines get
   the right cost type.
4. **Taxes.** The company and the customer are in Ontario. The Ontario fiscal position (from
   `l10n_ca`) applies 13% HST, and the seed products carry 13% HST.

The sample data (`data/ascci_holdback_sov_sample_data.xml`, `noupdate="1"`) sets the company's
province to Ontario and creates:
- the GC customer and its project manager;
- 4 products (Material, Labor, Travel/LOA, Subcontract);
- the project **Riverside Health Centre - Low Voltage Systems**;
- the confirmed order **S00002** (customer PO **MLGC-PO-24118**, $120,000);
- **SOV/2026/0001** with 6 original lines ($100,000, 10% on both) and **CO-001** ($20,000,
  10%).

No invoices are pre-created.

---

## 5. Tests

`tests/test_holdback_sov.py` uses `TransactionCase` and is tagged `post_install`, `-at_install`.
It builds its own contract, so it does not touch the sample records.

| Test | Covers |
|---|---|
| `test_01_progress_billing_and_release_scenario` | See the list below. |
| `test_02_zero_retention_triggers_single_release` | Holdback % set to 0 auto-creates one release ($10,000 + $1,300). Repeated 0%, 10% then 0%, and posting create no duplicate. Cancelling the release puts the balance back. |
| `test_03_change_order_waiver_releases_only_that_co` | Separate holdback lines per scope. Setting the CO to 0% releases only the CO holdback, and later CO billings carry no holdback. |
| `test_04_holdback_scope` | Labor-only scope, and the Travel/LOA and Subcontract mapping. |
| `test_05_overbilling_and_inputs` | Over-billing constraint, % and $ inputs, rounding. |
| `test_06_progress_billing_pdf` | The PDF renders the 8 required figures and amounts, plus the release variant. |
| `test_07_form_inputs` | UI flow through `Form`: type % or $ in the editable list, save, invoice. |

`test_01` covers the exact $60k / $25k / $15k / $10k scenario:
- holdback per invoice: 6,000, 2,500 and 1,500;
- tax on the net amount: 7,020, 2,925 and 1,755;
- journal items on Retention Receivable;
- cumulative figures, and the March 31 cutoff from the ledger (8,500);
- the release invoice: 10,000 + 1,300 = 11,300;
- the CO billed with 0% holdback: 20,000 + 2,600;
- the invoices listed on the sales order, with standard `qty_invoiced` untouched.

Run the tests (the running server on :8069 is not touched):

```bash
export PATH=/opt/homebrew/bin:/opt/homebrew/opt/postgresql@16/bin:/usr/local/bin:$PATH
cd ~/odoo && venv/bin/python odoo/odoo-bin -c odoo.conf -d "ASCCI-Demo-1" \
    -u ascci_holdback_sov --test-tags /ascci_holdback_sov --stop-after-init --http-port 8070
```

Expected result: `odoo.tests.result: 0 failed, 0 error(s) of 7 tests`.

---

## 6. Known limitations

- **One SOV per sales order.** Change orders are added to the same SOV. Adding the CO line to the
  sales order is optional.
- **Corrections.** To correct an SOV invoice, reset it to draft and edit or cancel it, and the SOV
  follows. A **credit note** (reversal) does not reduce the SOV billed-to-date: the SOV fields are
  not copied to reversals.
- **Draft progress invoices.** They count as billed and as retained holdback. If a release is
  created and an earlier *draft* progress invoice is then deleted, the release is larger than the
  remaining holdback. Post progress invoices before releasing.
- **Release account and taxes.** A release uses the account and taxes of the retained lines. If
  the company's Retention Receivable account changes mid-contract, the old balance is still
  released from the old account.
- **PDF snapshot.** Captured at creation. If you edit a draft invoice's lines by hand afterwards,
  the snapshot is not refreshed. The invoice totals and taxes on the PDF are always live.
- **Currency.** Single currency per contract (the sales order currency). No holdback-specific
  multi-currency handling.
- **No statutory reporting.** There are no Construction Act notices or certificate-of-substantial-
  performance documents, and no holdback on vendor bills (subcontractor holdback payable).
- The Progress Billing PDF uses the company's standard external layout. Its print menu entry is
  limited to SOV invoices.
