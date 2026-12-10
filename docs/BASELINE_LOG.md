# Benchmark baseline log

The pre-commit gate (`python -m benchmarks.harness check`) compares: test pass/fail counts, sha256 of every saved real-run output
(`golden_hashes`) and a hash of the configs. Re-capturing is a HUMAN decision and must be logged here with the diff reviewed first.
(`python -m benchmarks.harness` with no argument runs `capture` — always run `check` first.)

| date | tests | golden hashes | config hash | why |
|---|---|---|---|---|
| 2026-11-11 | 336 passed | (real Apple/Finch/Coca-Cola outputs) | a2839f14… | original frozen baseline |
| 2026-11-20 | 596 passed, 0 failed | **unchanged** | ff9b269a… | CoA configs corrected (`normal_balance` required, `account_class` added; Coca-Cola/Finch/Apple fixed), new CoAs added (`startup_saas_v1`, `xero_demo_global_v1`). Reviewed with the old baseline restored: `check` reported only "Config changed"; golden hashes identical, i.e. no real-data output changed. |

Note: a mistaken `capture` (no argument) overwrote the baseline once on 2026-11-20 before the diff was reviewed; the old file was restored from the original upload, diffed, then re-captured deliberately.
