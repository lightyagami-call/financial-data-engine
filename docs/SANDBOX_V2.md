# Sandbox v2 — answer-keyed dirty tables (SYNTHETIC)

Data: user-generated, seed 42: `raw_invoices` (100k), `raw_fpna_budget` (100k), `raw_saas_panel` (100,004; 2,174 customers x 46 months),
`fx_rates`, and row-level answer keys `truth_*.csv` (`is_dirty, severity_tier, bug_type, clean_value`). 15% dirty rows per table.
Run: `python -m benchmarks.sandbox_v2 <dir> --verbose`   ·   CI sample: `corpus/synthetic_sandbox_v2_sample/`   ·   code: `src/fde/tables/`

## Baseline: the existing engine could not read these files
`run_invoice_pipeline`, `run_plan_pipeline`, `run_mrr_pipeline` all raised on the raw CSVs (flat tables, not accounting exports). Fail-loud, but unusable —
so `src/fde/tables/` was added: parse -> repair-by-evidence **or** quarantine -> one decision per row.

## Result (development set — see caveat)
| table | rows | dirty detected | quarantined | repaired = answer key | repaired WRONG | silent | false positives on clean rows | rows/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| invoices | 100,000 | 100% | 6,750 | 8,250 | 0 | 0 | 0 / 85,000 | ~37-46k |
| fpna_budget | 100,000 | 100% | 3,451 | 11,549 | 0 | 0 | 0 / 85,000 | ~45-57k |
| saas_panel | 100,004 | 100% of non-no-op | 1,124 | 13,333 | 0 | 0 | 0 / 85,004 | ~21-23k |

543 SaaS `arr_10x_mismatch` rows are **no-ops** (closing MRR = 0, so the "corrupted" ARR equals the clean ARR): labelled dirty, nothing to corrupt.
Row order does not change outcomes (shuffle test; FP&A at set level because its duplicates are identical copies).

## Rules, and the trap each one answers
* **A value is repaired only when independent evidence fixes it uniquely; otherwise the row is quarantined.**
* GL names: only the 6 exact canonical strings pass. `6200 - AWS Cloud` *looks* mappable but its true account was 4000 -> auto-mapping would be a silent error. Quarantined for approval.
* Dates: `22/01/2025` is DD/MM but `12-11-2023` is MM-DD **in the same column**. One declared order silently mis-dated 528 invoices (first run). Now the convention per separator is
  **learned from the column's unambiguous values**; ambiguous with no evidence -> quarantine. Month-grain fields must land on day 1.
* Segment: casing-normalising `Mid Market` is WRONG when the customer is really SMB. Repair = the customer's modal segment across its other 45 months.
* Derived fields (variance, ARR, LTV, closing MRR) are recomputed; closing MRR is corroborated by next month's opening.
* Sign reversal is confirmed by the variance identity (`budget + variance = |actual|`) before repair.
* Format dirt (padding, tabs, currency prefixes) is RECORDED as a repair even when the value is unchanged — never silent.
* Duplicates: the row with the canonical id is the original; `inv-100007` / `BUD-…-DUP` are copies. Independent of row order.

## Defects found in OUR engine by this data (all fixed, all pinned by `tests/sandbox/`)
1. Single declared date order -> 528 wrongly repaired dates (first run). 2. Whitespace/tab normalisation not recorded (~3.3k "silent" rows).
3. Duplicate handling depended on row order (invoices, then FP&A by id, then FP&A by grain key).

## About the manifest totals
Rebuilt USD totals (accepted + true value of quarantined originals) fall 1.6–2.3% short of `clean_by_currency`; the gap is about the size of the duplicate rows
(USD gap 1.64M vs 1.61M of duplicate rows). Consistent with the generator counting a row's total BEFORE replacing that row with a duplicate (the v1 script
does `c_inv += tot` ahead of the `continue`): the manifest would then include invoices that are not in the file. **Hypothesis, not proven** — confirm in the v2 generator.

## What this does NOT prove
* **Scores are development-set scores**: rules were written after reading this seed's bug types. The honest test is a NEW seed (or new dirt types).
* Synthetic, uniform distributions; a pass is never "real data tested".
* v2 generator and a real README were not provided (README_v2.md contains only a `pbpaste` command), so rule changes between seeds are unknown.
* Quarantined rows need a human; 13% (invoices 6,750) of all rows are quarantined — fine for a safety-first engine, costly for operations.
