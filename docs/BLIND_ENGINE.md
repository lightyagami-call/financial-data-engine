# Blind table engine (M1-M5) and the independent auditor

**Goal:** take messy financial CSV/XLSX tables and produce output where *no wrong number is posted silently*.
"Blind" means the engine reads only `raw_*` files and `fx_rates` — never an answer key (`manifest.json` records `answer_keys_used: false`).
Answer keys exist only in the benchmark scorers, which grade the output afterwards.

## Data flow

```
raw_*.csv / raw_*.xlsx + fx_rates.csv
        │  read_text_robust(): UTF-8/BOM first, cp1252 fallback (file named in manifest)
        ▼
 ┌─ per-table VALIDATORS (src/fde/tables/) ───────────────────────────────────────────────┐
 │ M1 gl.py          journals: repair format dirt; entries posted whole or not at all       │
 │ M2 factory.py     invoices · payments · credit_notes · mrr_panel · budget_plan (SPECS)   │
 │ M3 statements.py  P&L · balance sheet · cash flow · trial balance (CSV and XLSX)         │
 │ rule: repair only what independent evidence in the SAME data fixes uniquely; else quarantine │
 └───────────────────────────────────────────────────────────────────────────────────────┘
        │  RowResult per row: decision = accepted | repaired | quarantined  (+ flags, repair log)
        ▼
 AUDITOR stage 1  (auditor.py, per table, schema-free, mined from the data itself)
   C1 conservation    every raw row ends in exactly one lane (nothing vanishes)
   C2 unlogged change a value that differs from raw must have a repair-log entry
   C3 double post     identical rows posted twice
   C4 invariants      a+b=c, a-b=c, a*b=c holding for >=97% of rows -> violators held
   C5 sign outlier    one sign per category (>=90%) -> minority held
   C6 dependency      low-cardinality X almost always fixes Y (>=95%) -> violators held
   C7 rare vocabulary a value seen once in a column with a real vocabulary -> held
        ▼
 AUDITOR stage 2  TIE GATE (export.py `_tie_gate`, across tables)
   a failed cross-table identity is evidence one side is wrong:
   single-cell ties (NI, depreciation, cash, TB closing/movement, budget actuals) -> both rows held
   aggregate ties (MRR - credit notes = revenue; GL = TB) -> held only if no row in that cell was already quarantined
        ▼
 WRITERS   posted/  review/  quarantined/  repairs/  ties_report.json  manifest.json
```

## The lanes (what each output directory means)

| Lane | Meaning | Who looks at it |
|---|---|---|
| `posted/` | accepted as-is, or repaired with a logged, evidence-backed fix, and not stopped by the auditor | downstream systems |
| `review/` | engine accepted it but the auditor has no positive evidence it is clean (reason column says why) | a human |
| `quarantined/` | engine proved it bad or ambiguous (reason, flags, attempted repairs kept) | a human |
| `repairs/` | every changed cell: old → new, method, flag (audit trail) | auditors |

## Design choices worth defending

1. **Default-deny posting.** "No rule fired" is not evidence of clean. The auditor is a separate last gate, so the core engine is unchanged and the guarantee is easy to explain and test.
2. **Nothing is invented.** Repairs need same-data evidence (sibling USD column, waterfall identity, neighbouring months, entry balance). Duplicates are resolved to one survivor or quarantined.
3. **No dataset-specific rules in the auditor.** Invariants, sign rules and dependencies are mined from the data at run time; thresholds are constants (`auditor.py`).
4. **Cross-table ties are detectors, not just reports.** Single-cell ties are 100% exact after the gate on the sample.
5. **Honest about collateral.** When a tie breaks the engine cannot tell which side is wrong, so it holds both; the scorer reports those false holds.

## Measured result (bundled sample, `corpus/finance_factory_tune_tiny`, seed 42, CSV input)

Run `make demo`. Posted rows that differ from the clean truth, 10 tables, ~2,700 rows:

| | wrong posted | clean rows held in `review/` (false holds) |
|---|---:|---:|
| engine only | 43 | 0 |
| engine + auditor + tie gate | **24** | 32 (≈1.2%) |

Single-cell ties: 6 of 6 exact (36/36, 36/36, 36/36, 216/216, 216/216, 199/199). `mrr_minus_cn_eq_pnl_rev` 32/36 and `gl_eq_tb` 770/832 remain off because quarantined rows legitimately leave gaps.

## Known limits (do not oversell)

* **This is the tune/development sample.** Rules and thresholds were shaped while looking at this seed. The honest test is a fresh holdout seed (`make bench DIR=<holdout>`); it has not been run.
* **~1% silent amount drift is undetectable** from a single row; it is only caught when a cross-table tie covers that cell. The 24 rows still posted are rows with no tie coverage (GL cells already explained by quarantine, invoices, credit notes, uncovered statement lines).
* When a tie breaks, both sides are held (collateral). A witness-vote step could shrink this; not built.
* Synthetic data only for M1-M5. Real-system evidence exists only for the older pipeline (see `LIMITATIONS.md`).
* Legacy readers outside `src/fde/tables/` (`accounting/gl_reader.py`, `core/tabular.py`) still assume UTF-8.
* Mined-invariant and dependency thresholds (97 / 90 / 95%) are untuned constants; on tiny tables (<30 rows) the mined checks are skipped.

## Extending

New table: add a `SPECS` entry in `factory.py` (key, currency column, date columns, amount pairs) and a benchmark; the auditor needs no change. New cross-table identity: add one `pair(...)` line in `_tie_gate` and the same identity in `_compute_blind_ties`.
