# M3 — Financial Statements (P&L, Balance Sheet, Cash Flow, Trial Balance) on the finance-factory bundle (SYNTHETIC; tune seed only)

Run: `python -m benchmarks.factory_statements <dir>` · code: `src/fde/tables/statements.py` · CI sample: `corpus/finance_factory_tune_tiny/`
Holdout: **not opened, not scored.** `hidden_answer_key.json` and `out_holdout_standard/` were never opened. Rules below were calibrated on CLEAN data first on the TUNE seed only.

## Result — out_tune_standard (36 months, CSV & XLSX)

| Statement | Format | Keys | Accepted | Repaired OK | Quarantined | Repaired WRONG | Double-Post | Silent (Undetectable) | Clean-Key FP |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `pnl_statement` | CSV | 324 | 267 | 46 | 3 | **0** | **0** | 8 (8) | **0** |
| `pnl_statement` | XLSX | 324 | 267 | 44 | 5 | **0** | **0** | 8 (8) | **0** |
| `balance_sheet` | CSV | 360 | 297 | 50 | 4 | **0** | **0** | 9 (9) | **0** |
| `balance_sheet` | XLSX | 360 | 297 | 49 | 5 | **0** | **0** | 9 (9) | **0** |
| `cash_flow` | CSV | 396 | 328 | 44 | 13 | **0** | **0** | 11 (10) | **0** |
| `cash_flow` | XLSX | 396 | 328 | 43 | 14 | **0** | **0** | 11 (10) | **0** |
| `trial_balance` | CSV | 432 | 361 | 58 | 3 | **0** | **0** | 10 (9) | **0** |

## Rules & Calibration
* **XLSX Parsing (`read_statement_xlsx`):** Skips top title/subtitle/blank rows, locates the header row, and filters `"Section: ..."` and `"Subtotal ..."` divider rows.
* **Calibrated Clean Equations (0 / 36 months failed on clean):**
  * P&L: `4000 - 5000 = GP`, `GP - (6000 + 6100 + 6200) = EBITDA`, `EBITDA - 6500 = NI`.
  * Balance Sheet: `1000 + 1100 + 1500 = TOT_A`, `2000 + 2100 = TOT_L`, `3000 + 3100 = TOT_E`, `TOT_L + TOT_E = TOT_A`.
  * Cash Flow: `NI + DEPR + D_AR + D_TAX + D_DEF = CFO`, `CFO + CFI + CFF = NET_CF`, `BEG_CASH + NET_CF = END_CASH`, and `END_CASH[m-1] = BEG_CASH[m]`.
  * Trial Balance: `opening + debit - credit = closing` holds universally across all account types (`0 / 432` clean rows failed); `sum(debit) = sum(credit)`, `sum(opening) = 0`, `sum(closing) = 0`.
* **Zero-Corruption Controls:** Missing (`null`/`TBD`/`inf`) cells in statements are repaired only when corroborated by 2 independent equations (or cross-month `END_CASH` + `NET_CF` in Cash Flow); non-negative codes/columns (`debit`, `credit`, BS except `3100`, P&L except `EBITDA`/`NI`) enforce `>= 0`.

## What this does NOT prove
Development-set score on one synthetic tune seed; cross-phase ties (`GL -> P&L`, `MRR - credit_notes = revenue`, `AR`) are M4; holdout is untouched until M5.
