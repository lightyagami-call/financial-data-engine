# Financial Data Engine (FDE)

**A zero-corruption cleaner for messy financial data.** It turns dirty ledgers, statements and subledgers into output where every number is either *proven clean*, *repaired with logged evidence*, or *held back for a human* — never silently wrong.

Built solo. Read [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) before quoting any number.

## The idea in one picture

```
 raw CSV/XLSX ──► validators ──► decision per row ──► independent AUDITOR ──► four lanes
 (messy, mixed     (repair only      accepted /          conservation, mined      posted/      clean, evidence-backed
  formats, dup,     with same-data    repaired /          invariants, rare          review/      accepted but unproven
  encodings)        evidence)         quarantined         values, cross-table       quarantined/ provably bad / ambiguous
                                                          tie gate                  repairs/     every changed cell, old→new
```

Blind by construction: the engine reads only `raw_*` files. `manifest.json` records `answer_keys_used: false`; answer keys are used only by benchmark scorers afterwards.

## Try it (2 minutes, offline, no API key)

```bash
python -m venv .venv && source .venv/bin/activate
make install
make test        # 638 tests
make demo        # blind export of a 3.4k-row dirty synthetic sample, then graded against the hidden answers
```

`make demo` output on the bundled sample (seed 42, 10 tables): 43 wrong values would have been posted by the engine alone; with the auditor and tie gate **24**, at the cost of **32 clean rows (≈1.2%)** sent to human review. 6 of 6 single-cell cross-table accounting ties are exact. This is the *development* sample — see the limits below.

## What is in the repo

| Layer | What | Where |
|---|---|---|
| **Blind table engine (M1–M5)** | GL, invoices, payments, credit notes, MRR, budget, P&L, balance sheet, cash flow, trial balance; auditor; cross-table tie gate; exporter | `src/fde/tables/`, `benchmarks/factory_*.py`, `docs/BLIND_ENGINE.md` |
| **Core pipeline** | Excel → canonical grains → derive/reconcile → gate → package, with Decimal money, strict periods, declared sign policy | `src/fde/pipeline/`, `grains/`, `accounting/`, `saas/`, `billing/`, `planning/`, `package/` |
| **AI guardian stack** | Guardian, Diagnostician, COA Drafter, Triage, Explainer, Debate — LLMs never produce ledger numbers | `src/fde/ai/` |
| **Governance** | Policy, roles, workflow, hash-chained audit, waiver expiry/revocation (G1–G9) | `src/fde/governance/` |
| **Evidence** | Real Xero demo exports with expected values independent of the engine | `corpus/real_system_demo/` |

## Principles

1. **Default-deny posting** — "no rule fired" is not proof of clean; unproven rows go to `review/`.
2. **Never invent** — repair only when independent evidence in the same data fixes it uniquely.
3. **Nothing vanishes** — every raw row ends in exactly one lane; conservation is checked.
4. **Ambiguity is an error** — `03/04/2025` is not a date until a convention is declared or learned.
5. **Cross-table ties are detectors** — a broken accounting identity holds the rows behind it.
6. **LLM safety by structure** — agents emit templates; the engine substitutes and verifies numbers.
7. **Say what is not proven** — every doc states its limits.

## Docs

* [`docs/BLIND_ENGINE.md`](docs/BLIND_ENGINE.md) — data flow, lanes, auditor checks, measured result, limits
* [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — core pipeline and invariants (where each is enforced and tested)
* [`docs/DECISIONS.md`](docs/DECISIONS.md) — ADR-1..10
* [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md), [`docs/REVIEW_FINDINGS.md`](docs/REVIEW_FINDINGS.md) — what is and is not proven; defects found and their regression tests
* `docs/FACTORY_M1_GL.md` … `FACTORY_M4.md`, `SANDBOX_V2.md`, `STRESS_BENCHMARK.md` — per-module evidence
* `docs/archive/` — older week summaries and the original handoff notes

## Honest limits

* M1–M5 numbers are on a **synthetic, development** seed whose bug types shaped the rules. A fresh holdout run is the real test and has not been done.
* A ~1% silent amount drift is invisible to any single-row rule; it is caught only where a cross-table tie covers the cell.
* Single currency per run in the core pipeline; calendar months only; real-system evidence covers one Xero demo company.
* The LLM paths were tuned on one model and have no held-out eval; deterministic code carries the guarantees.

## Tech

Python 3.13 · Polars · Pandera · Pydantic v2 · openpyxl · rapidfuzz · pytest · hypothesis · OpenAI-compatible LLM client (optional)

MIT licensed.
