# M4 — Cross-Phase Ties on the finance-factory bundle (SYNTHETIC; tune seed only)

Run: `python -m benchmarks.factory_ties <dir>` · code: `benchmarks/factory_ties.py` · CI sample: `corpus/finance_factory_tune_tiny/`
Holdout: **not opened, not scored.**

## Clean-Layer Ties Verified (Exact 0-cent diff)
* `GL -> Trial Balance`: `864/864` debit/credit checks exact (`out_tune_tiny`, where `gl_journals` is present).
* `Trial Balance -> Balance Sheet`: `216/216` closing balance checks exact (`1000, 1100, 1500, 2000, 2100, 3000` × 36 months).
* `Trial Balance -> P&L`: `216/216` monthly movement checks exact (`4000..6500` × 36 months).
* `P&L <-> Cash Flow`: `36/36` Net Income and `36/36` Depreciation exact.
* `Balance Sheet <-> Cash Flow`: `36/36` Ending Cash (`1000 == END_CASH`) exact.
* `Budget Plan -> P&L`: `216/216` actuals exact.
* `MRR - Credit Notes -> P&L Revenue (4000)`: `36/36` exact (`sum(mrr_usd_minor) - sum(credit_note subtotal_usd_minor) == 4000`).
* `AR Rollforward (BS 1100 delta vs Inv - Pay - CN)`: differs by FX/tax rounding on non-USD AR (calibrated, not an exact identity).

## Engine-Posted Tie Reconciliation (from `raw_*`)
* `bs_cash_eq_cf_end_cash`: `36/36` exact (`0` diff).
* `pnl_ni_eq_cf_ni`: `34/36` exact (2 months reflect `1%` `undetectable_by_rule` drift).
* `tb_closing_eq_bs`: `209/216` exact (exposes quarantined rows and 1 silent `sign_reversal` on `3000`).
* `mrr_minus_cn_eq_pnl_rev`: posted MRR is ~3.9% below clean P&L `4000` solely because unrepairable MRR rows are quarantined rather than guessed.
