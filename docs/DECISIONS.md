# Architecture decision records

## ADR-1  Contract-first, additive-only
`HandoffManifest` is the single source of truth between engines. Fields are only ever added (v1.0 → 1.1 sign/unit/period
facts → 1.2 `extensions`, `entity`, `gate`). Per-source facts live under `extensions[<source>]` so new phases never churn
the core contract. *Why:* downstream engines pin a version; a silent change is a silent corruption.

## ADR-2  Decimal money, integer minor units
The first engine did `int(round(float(x) * 100))`: 1.005 became 100.4999… → 100. Now `Decimal(str(x))`, HALF_UP, `int`.
Currency exponent is table-driven (JPY 0, KWD 3). *Why:* a one-cent error that depends on binary representation is
undetectable and unexplainable to an auditor.

## ADR-3  Sign is a declared policy, not an inference
Files mix `(4,000)` and `4,000` for expenses **in the same column**. A global flip corrupts half the rows; guessing per row
is unauditable. So a run declares `sign_policy`; rows that contradict it are quarantined as `sign_conflict`; a reviewer may
approve per-label overrides; the audit (kept/flipped/conflicts/overridden) is in the manifest. Undeclared + mixed → warn.

## ADR-4  Ambiguity is an error
`03/04/2025` is not a date until someone says DMY or MDY. Unparseable periods are quarantined (`bad_period`), never
defaulted to the run period. *Why:* mis-dating silently moves money between months.

## ADR-5  Quarantine unit follows the accounting unit
Journals: the **entry** (never partially posted). Subscriptions/plan: the **source row**, all-or-nothing. An entry whose
every line was rejected at read is a *lost entry* and still counts toward the gate.

## ADR-6  Accounting identity is not waivable
A ≠ L + E, Σdr ≠ Σcr, or an empty ledger is FAIL regardless of quarantine ratio (governance G1).

## ADR-7  Never auto-merge customers on similarity
A false merge corrupts every KPI; a missed merge shows as churn+new a human can review. Exact canonical match merges;
fuzzy-near is queued; merges require approval and are recorded. Unicode-aware canonicalisation (found by fuzzing).

## ADR-8  Provider-agnostic, safe by construction
One OpenAI-compatible client covers hosted and local models. Construction is free (lazy). Pricing unknown ⇒ cost 0 **and**
`pricing_known=False`. The safety claim is structural (LLM never produces ledger numbers) and is *measured* by the model
matrix, not asserted.

## ADR-9  The package gate re-derives from artifacts
Cross-source checks read the written parquet, not in-memory state, because that is what the forecast engine will read.
Every artifact is sha256-indexed; `verify_package` detects drift.

## ADR-10  One writer per run directory; atomic writes
PID-stamped lock (dead/own PID taken over, live foreign PID refused). Manifests and package files are written via
temp-file + fsync + `os.replace`.
