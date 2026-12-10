# M1 — GL (Phase 3) on the finance-factory bundle  (SYNTHETIC; tune seed only)

Run: `python -m benchmarks.factory_gl <dir>` · code: `src/fde/tables/gl.py` · CI sample: `corpus/finance_factory_tune_tiny/`
Holdout: **not opened, not scored.** `hidden_answer_key.json` and the generator's holdout code were never read. Rules below were developed on the TUNE seed only.

## Result — out_tune_standard (282,0xx raw lines, 276,844 clean lines, 5.9 s, ~48k lines/s)
Judged on what is POSTED per (journal, line) key, compared with `clean_gl_journals.csv`:

| outcome | lines |
|---|---:|
| correct as-is | 226,032 |
| repaired, equals clean | 32,315 |
| quarantined | 16,369 |
| **repaired WRONG** | **0** |
| **double-posted duplicates** | **0** |
| silent wrong value | 2,128 — **all `undetectable_by_rule`** (≈1% drift on `local_amount_minor`) |
| clean-entry false positives | 149 keys — all entries holding an *ambiguous near-duplicate* (conservative quarantine) |

All 5,537 duplicate rows (suffix, case, identical, near) are dropped or resolved to a correct survivor.

## Rules (calibrated on CLEAN data first)
* Format dirt repaired: padding, thousands comma, `$206.40` / `324.00 EUR` / `684,00` (major-unit text -> minor), literal `\x00\x07` tails, Excel serial dates, dates whose
  day/month order depends on the separator (learned from the column), `FY22-Q1` months (derived from posting_date and quarter-checked).
* A repair that can change an AMOUNT (sign, parentheses, major-unit) is kept only if its entry then balances; otherwise quarantined.
* Null tokens, impossible dates, unknown accounts, unbalanced entries -> quarantine. Entries are posted whole or not at all.
* Duplicates keyed on (canonical journal id, line no); identical copies drop the non-canonical one; near-duplicates resolved by local/USD consistency, else quarantined.

## Findings
1. Scoring by `row_uid` is wrong when the generator builds a duplicate from the CLEAN value and dirties the original (the engine's correct survivor looked "silent"): books are now scored per (journal, line) key.
2. `usd ≈ local x fx` holds on only ~96% of CLEAN lines, and **account 1100 (AR) in USD-only entries has `usd = local x 1.08`** (tax-inclusive) on 1,021 clean lines. So the local-vs-USD identity cannot be a hard rule.
3. The 1% drift is constant (±1%), exactly like legitimate ratios (1.08), so it cannot be separated from clean structure without domain knowledge. It is reported, not hidden: the engine misses 2,128 of 6,921 undetectable rows (31%); the rest are caught incidentally (other bugs / duplicates).
4. "NUL control chars" are literal text `\x00\x07`, not bytes.

## What this does NOT prove
Development-set score on one synthetic seed; GL only (not P&L/BS/CF/TB, MRR, invoices, budget — M2/M3); the holdout is untouched.
