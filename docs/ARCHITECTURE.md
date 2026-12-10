# Architecture

> Two layers live in this repo. This document describes the **core pipeline** (readers → grains → gates → package). The **blind table engine** with its independent auditor is in [BLIND_ENGINE.md](BLIND_ENGINE.md).

One sentence: **every source type goes through the same shape — read → clean/map → canonical grain → contract →
derive & reconcile → gate → manifest — and a package gate then proves the sources describe one company.**

```
                        messy exports (xlsx / csv)
   P&L · BS · CF   │   GL / journal   │   subscriptions / MRR   │   budget   │   invoices + payments
        │                  │                    │                    │              │
        ▼                  ▼                    ▼                    ▼              ▼
  ┌───────────────────────────────────────────────────────────────────────────────────────────┐
  │ READERS   layout-tolerant: title rows, merged cells, wide|long, continuation lines,        │
  │           Total rows are RECONCILED (control totals), never dropped                        │
  │ CORE      money (Decimal) · periods (strict, ambiguity = error) · signs (declared policy)  │
  │ MAPPERS   CoA alias/fuzzy+approval · customer identity (never auto-merge on fuzzy)        │
  └───────────────────────────────────────────────────────────────────────────────────────────┘
        │ canonical grains (additive-only contract, version in manifest)
        ▼
   ledger_line │ journal_line │ customer_period │ plan_line │ invoice_line
        │
        ▼  derive + reconcile (exact, integer minor units)
   TB → P&L / BS / CF (A=L+E never waivable) │ MRR waterfall + KPIs │ variance │ AR roll-forward, aging, deferred revenue
        │
        ▼  per-source GATE  (PASS │ PASS_WITH_WARNINGS │ FAIL)  +  quarantine (nothing vanishes)  +  manifest
        │
        ▼  PACKAGE GATE  (re-derives cross-source checks FROM THE WRITTEN ARTIFACTS, hashes every file)
   package.json ── verify_package() ──► downstream engines (forecast, unit economics)

 Around it:  AI guardian stack (Guardian · Diagnostician · COA Drafter · Triage · Explainer · Debate)
             provider layer (any OpenAI-compatible endpoint, incl. local) · redaction · hash-chained audit
             governance G1–G9 · eval harness · benchmark gate · mutation + property tests
```

## Invariants and where they live

| Guarantee | Enforced in | Pinned by |
|---|---|---|
| Money is never a binary float; half-up to minor units | `core/money.py` | `test_money_half_up_*`, property tests |
| An ambiguous or unparseable date is an error, never a guess | `core/periods.py` | `test_period_*`, `test_ambiguous_*` |
| Expense/revenue sign is **declared**; contradictions are quarantined, not flipped silently | `core/signs.py` | `test_mixed_signs_are_surfaced_not_silent` |
| CoA: `normal_balance` required and consistent with `account_class` | `config/coa.py` | `test_expense_cannot_be_credit_normal` |
| Every input row is ledger **or** quarantine (never absent) | each pipeline `no_silent_drops` (computed) | `test_no_silent_drops_is_computed` |
| Journals are quarantined by **entry**, never by line | `accounting/pipeline.py` | `test_planted_defects_are_quarantined_by_entry…` |
| Lost entries (all lines rejected at read) still count toward the gate | `accounting/pipeline.py` | `test_ambiguous_quickbooks_dates_are_not_silently_dropped` |
| Σ debits = Σ credits; A = L + E every period; CF ties to Δcash | `accounting/ledger.py`, `statements.py` | `test_clean_export_ties_to_independent_truth` |
| MRR waterfall closes exactly; opening(t+1) = closing(t) | `saas/mrr.py` | property test over random panels |
| Customers are never merged on fuzzy score alone | `saas/identity.py` | `test_identity_variants_merge_but_near_duplicates_do_not` |
| AR roll-forward closes; subledger ties to GL (AR, deferred, revenue, tax) | `billing/*` | `test_subledger_ties_to_gl…`, tamper test |
| Variance = actual − plan; missing sides flagged, never zero-filled | `planning/variance.py` | `test_unbudgeted_and_plan_only…` |
| Sources agree with each other; artifacts are tamper-evident | `package/gate.py` | `test_tampering_…`, `test_package_detects_gl_that_disagrees_with_mrr` |
| One writer per run dir; manifests are written atomically | `core/atomic.py` | `test_run_lock_*`, `test_atomic_*` |
| LLM output never becomes a ledger number | agents emit templates; engine substitutes + verifies | eval harness, `ai/matrix.py` |

## Canonical conventions (one place, so nobody guesses)

* **Minor units**: integers; `unit_scale` declares "in thousands/millions".
* **Natural-positive** for revenue/expense classes; `variance = actual − plan`.
* **Debit-positive** `net = debits − credits` in the trial balance.
* **MRR** is a month-end snapshot; annual = amount/12 (half-up).
* **Periods** are calendar months (month-end dates); fiscal-year start only controls P&L reset.
* **Provenance** (`synthetic | real_anonymized | real_system_demo`) travels with every manifest and is never blended in a claim.
