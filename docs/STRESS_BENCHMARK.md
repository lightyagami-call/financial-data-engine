# Stress & chaos benchmark

`python -m benchmarks.stress --chaos --trials 20` · `python -m benchmarks.stress --scale 10000 200000 1000000`
Baseline: `benchmarks/stress_baseline.json` (1 vCPU sandbox, Python 3.12, Polars 2.1, CSV input).

## Chaos — the REAL Xero export, seeded defects with known truth (15 trials per defect)

Metric that matters: **silent corruption** = the posted books differ from the truth of the untouched entries.

| defect | what is injected | trials | flagged / identical books | silent corruption |
|---|---|---:|---|---:|
| unbalanced | +cents on a line of 3 random entries | 15 | 15 flagged | **0** |
| unknown_account | unmapped account in 3 entries | 15 | 15 flagged | **0** |
| sign_flip | debit/credit swapped on a line | 15 | 15 flagged | **0** |
| bad_date | impossible date | 15 | 15 flagged | **0** |
| truncated | last 1-12 rows cut off | 15 | 15 flagged | **0** |
| duplicate_entry | whole entry re-imported under a new id | 15 | 15 flagged | **0** |
| text_money | amounts as "1,234.50" | 15 | 15 identical | **0** |
| shuffled | rows in random order | 15 | 15 identical | **0** |
| blank_rows | blank rows every 2-9 lines | 15 | 15 identical | **0** |
| shifted_header | 0-12 title rows above the header | 15 | 15 identical | **0** |

**The harness has teeth** (`test_the_harness_itself_has_teeth`): with the entry-balance check disabled, 6/6 unbalanced and 6/6 sign-flip trials become silent corruption.

## Scale — generated ledgers, each size in its own process, books compared to an independent aggregation

| lines | entries | seconds | lines/s | peak RSS | books exact |
|---:|---:|---:|---:|---:|:--:|
| 10,001 | 3,638 | 0.66 | 15k (fixed overhead) | 95 MB | yes |
| 50,003 | 18,171 | 0.98 | 51k | 143 MB | yes |
| 200,002 | 72,665 | 4.35 | 46k | 342 MB | yes |
| 1,000,002 | 363,454 | 21.5 | 46k | 1,425 MB | yes |

Linear (200k → 1M: 5× lines, 4.9× time). ~1.4 KB of RAM per line.

## What this does NOT prove
* Scale data is generated, not a real million-line ledger. Chaos uses real data but only one company / one system / 5 months.
* **Memory-bound, not streaming:** ~4 GB RAM ≈ 2.5 M lines. A real >2 M-line ledger needs chunked processing (not built).
* XLSX parsing (openpyxl) is far slower than CSV; not measured here.
* A *wholly missing* entry (deleted, not corrupted) is undetectable without an external control total; books still balance.
* Single-threaded; no concurrency soak test beyond the run-lock unit tests.
