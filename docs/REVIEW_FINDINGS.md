# Review findings (how each was found, how it was fixed)

Found by running the project and probing it with a messy synthetic P&L, then by the new phases' own tests, property tests and mutation tests.

| # | Finding | Found by | Fix | Regression test |
|---|---|---|---|---|
| 1 | Mixed expense signs (COGS −4000, Salaries +9000) passed the gate | probe file | declared sign policy, `sign_conflict` quarantine, audit | `test_mixed_signs_are_surfaced_not_silent` |
| 2 | Unparseable period silently booked into the default period | probe file | strict `parse_period`, `bad_period` quarantine | `test_bad_period_row_is_quarantined_not_defaulted` |
| 3 | Manifest hardcoded `source_type="pnl"`, `control_totals=[]`, `no_silent_drops=True` | reading `run.py` | computed from the run | `test_manifest_source_type_and_unit_scale`, `test_control_totals_*` |
| 4 | CoA `normal_balance` defaulted to credit, so every expense was mislabelled | reading config | field required + class/normal-balance validator; 3 configs fixed | `test_expense_cannot_be_credit_normal` |
| 5 | `int(round(float*100))` off by a cent (1.005) | code review | Decimal, HALF_UP | `test_money_half_up_no_binary_float_error` |
| 6 | Reader found Total rows then discarded them | code review | control-total reconciliation | `test_control_totals_are_computed_from_sheet_total_rows` |
| 7 | LLM client hardwired to one vendor; 15 tests needed an API key | running the suite | provider layer, lazy client | `test_any_openai_compatible_endpoint_works…` |
| 8 | Fresh clone broke: `pyyaml` missing, harness called bare `pytest` | fresh install | requirements + `sys.executable` | suite runs offline |
| 9 | Entries rejected at read vanished from gate arithmetic | Phase 3 tests | "lost entries" counted | `test_ambiguous_quickbooks_dates_are_not_silently_dropped` |
| 10 | Duplicate detector flagged different customers' same-day payments | Phase 3 tests | description in fingerprint | clean-export tests |
| 11 | Undeclared negative-expense budget gave garbage variance silently | self-review of my own test | plan-vs-actual sign check | `test_expenses_negative_budget_needs_declared_policy…` |
| 12 | Cyrillic/CJK customer names canonicalised to "" | hypothesis | Unicode-aware canonical | `test_non_latin_and_accented_customer_names_are_never_erased` |
| 13 | No test for fiscal-year reset / carry-forward | mutation testing (59% first run) | tests spanning year boundary | `test_pnl_resets_at_fiscal_year_start…` |
| 14 | Excluded cash-flow movement ('none' category) was silent | mutation-killer test | issue message | `test_cash_flow_categories_none_vs_missing…` |

| 15 | **Real Xero export:** `Reference` (often blank) was chosen as the entry id instead of `Journal ID`, because the first matching column won | first real file (Xero Demo Company) | alias ranking: best-ranked header wins, one column serves one key (GL reader and tabular loader) | `test_journal_id_beats_a_blank_reference_column` |
| 16 | **Real Xero export:** footer "Net movement" row was rejected as a bad date | first real file | treated as a total row | `test_net_movement_footer_is_a_total_not_a_bad_date` |
| 17 | **Real labels:** "Sales" fuzzy-matches "Sales Tax Payable" at 0.90 — would turn revenue into a liability if auto-applied | first real file | confirmed: fuzzy is suggestion-only (needs approval) | `test_fuzzy_never_auto_maps_sales_to_sales_tax` |

Not fixed: legacy `pipeline/reader/tb_reader.py` still guesses date formats and treats amounts as pre-scaled minor units. Use `accounting/gl_reader.py` for new work.

## Self-inflicted regression, caught by re-running the REAL Phase 1-2 data
After the Phase 2.5 changes the real Apple/Finch/Coca-Cola runs were NOT re-run (only unit tests). Re-running them showed:
all 5 ledgers identical to the saved baselines, `source_type` now correct (`cf`, `bs`), but **Finch P&L went PASS -> PASS_WITH_WARNINGS**:
my new control-total check treated derived/repeated rows ("700", stacked programs) as section totals. Fix: only unique "Total/Subtotal" labels are
reconciled; others are skipped and counted in `extensions.control_totals`. Guard: `python -m benchmarks.real_regression` and `tests/real/test_phase12_real_regression.py`.
Also found: `xlsxwriter` was an undeclared dependency of the dev scripts (now in requirements-dev.txt).

## Real Xero invoice & budget reports (finding log)
| # | Finding | Consequence |
|---|---|---|
| 18 | Receivable Invoice Detail is grouped by invoice number, line-level, with NO customer, due date or payments; Payable is grouped by contact with blank references | Phase 6's flat-invoice input contract does not match Xero's reports; `billing/xero_reports.py` reads them and reconciles to the GL |
| 19 | Xero exports ship Total rows as formulas with no cached value (they read 0) | totals are rebuilt from lines, never trusted |
| 20 | Draft and voided documents appear in the reports but not in the GL | excluded by status; reconciliations tie exactly |
| 21 | A receivable invoice line ("Delivery charge") posts to Freight & Courier, not Sales | revenue reconciliation compares to ALL revenue-side accounts, not only "Sales" |
| 22 | Demo company has no budget (all budget cells 0) | Phase 5 cannot be verified on real plan data; `plan` pipeline refuses the report with guidance instead of failing obscurely |

## Sandbox v2 (synthetic answer-keyed tables)
| # | Finding | Fix |
|---|---|---|
| 23 | Existing pipelines cannot ingest flat CSV tables (all three raised) | `src/fde/tables/` validators |
| 24 | A single declared date order silently mis-dated 528 invoices (`12-11-2023` is MM-DD, `22/01/2025` is DD/MM in one column) | order learned per separator from unambiguous values; else quarantine |
| 25 | Format dirt (padding/tabs) normalised but not recorded | recorded as a repair |
| 26 | Duplicate handling depended on row order (shuffle test) | canonical-id row is the original; order-independent |
| 27 | Segment casing-normalisation can contradict the customer's true segment | repair = customer's modal segment |
| 28 | GL variant `6200 - AWS Cloud` was truly account 4000 | only exact canonical names accepted |
