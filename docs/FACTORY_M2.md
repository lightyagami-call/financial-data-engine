# M2 — Operational Flat Tables on the finance-factory bundle (SYNTHETIC; tune seed only)

Run: `python -m benchmarks.factory_tables <dir> [table ...]` · code: `src/fde/tables/factory.py` · CI sample: `corpus/finance_factory_tune_tiny/`
Holdout: **not opened, not scored.** `hidden_answer_key.json` and `out_holdout_standard/` were never opened. Rules below were developed on the TUNE seed only.

## Result — out_tune_standard (5.5 s total across all 5 tables)
Judged on what is POSTED per business key, compared with `clean_<table>.csv`:

| table | keys | accepted | repaired ok | quarantined | repaired WRONG | double-post | silent (undetectable) | clean-key false positives |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `invoices` | 55,262 | 46,121 | 6,633 | 1,756 | **3** | **0** | 749 (729) | **15** (0.027%) |
| `payments` | 55,970 | 46,172 | 7,208 | 1,692 | **0** | **0** | 898 (892) | **11** (0.020%) |
| `credit_notes` | 1,544 | 1,279 | 162 | 84 | **0** | **0** | 19 (19) | **0** (0.000%) |
| `mrr_panel` | 69,983 | 57,809 | 9,398 | 2,776 | **0** | **0** | 0 (0) | **42** (0.060%) |
| `budget_plan` | 216 | 181 | 25 | 10 | **0** | **0** | 0 (0) | **0** (0.000%) |

On `out_tune_tiny` (`corpus/finance_factory_tune_tiny/`): **0 repaired wrong, 0 double-post, 0 false positives** across all 5 tables.

## Rules & Fixes (calibrated on CLEAN data first)
* **Customer master (`benchmarks/factory_tables.py`):** `_dense_customers()` selects the largest contiguous numeric `CUST-*` block (gap `<= 50`), isolating `CUST-99999` orphans (~300 silent orphan invoices and 1 MRR wrong repair eliminated).
* **Duplicate survivor key canonicalisation:** Non-quarantined survivors with `-DUP` / casing / whitespace key variants write canonical keys into `out` and log a `duplicate_key_variant` repair.
* **Status vocabulary & cross-table checks:** Status vocabulary threshold set to `1.0%` (keeps valid `OPEN` invoices at `1.15%` while catching dirty `VOID` at `0.51%` and `PAID` in payments at `0.62%`). Clean `PAID` invoices never have `0 < sum(SUCCEEDED payments) < total_minor` when no credit note exists (`0 / 48,647`), catching `PARTIAL -> PAID` contradictions without false-positiving on missing payments.
* **Non-USD sibling reliability & payment corroboration:** `credit_notes` added to `NON_USD_SIBLING_UNRELIABLE` alongside `payments` (eliminating 208/210 false positives). Non-USD `payments` format repairs and `near_duplicate` conflicts are corroborated against matching `invoices` (`customer_id`, `currency`, `total_minor`).
* **`mrr_panel` contract start & chain tie-breaker:** Calibrated on CLEAN (`0 / 3,200` customers have >1 `contract_start_date`): dominant `contract_start_date` (`count >= 3` and `>= 2x` runner-up) quarantines swapped-customer rows before deduplication, and unambiguous neighbor chain checks (`opening == prev.closing`, `closing == next.opening`) break `near_duplicate` ties.
* **`budget_plan`:** Never solves a missing field from an already-repaired field; quarantines `actual - plan != variance` when all 3 fields are present instead of overwriting `variance_usd_minor` (eliminating all 4 wrong repairs).

## What this does NOT prove
Development-set score on one synthetic tune seed; `invoices` still has 3 multi-bug `repaired_wrong` where `OPEN`/`OVERDUE` was flipped to `PAID` alongside a valid repairable date/sign bug (indistinguishable from clean `PAID` invoices whose payments were corrupted in `raw_payments.csv`); holdout is untouched until M5.
