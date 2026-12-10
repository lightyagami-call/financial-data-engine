# Defense Framework — Financial Data Engine

**Version:** 1.0 | **Date:** 2026-11-02 | **Author:** Adesh
**Purpose:** Prevent the class of bugs that cost 9 rounds on a 113-char label.

## 6-Layer Stack

| Layer | Purpose | Where | Status |
|---|---|---|---|
| L0 Tooling | Patch safety, diagnostics | `dev/` | ✅ Built |
| L1 Config Governance | COA versioning, validation | `config/coa/`, `src/fde/config/` | ✅ Built |
| L2 Contract | Pydantic frozen models | `src/fde/contract.py`, `src/fde/grains/` | ✅ Existing |
| L3 Pipeline | 8-stage engine | `src/fde/pipeline/` | ✅ Existing |
| L4 Observability | Lineage, audit, fingerprints | `outputs/<run_id>/`, manifest | 🟡 Partial |
| L5 Process | Written rules for humans | This doc | ✅ Written |

## L0 — Tooling Guards

- `dev/patch.py` — `patch(path, old, new)` asserts both sides. Zero silent skips.
- `dev/diag.py` — `diag_string(label, value)` prints repr+len+ascii+non-printable.
- **Rule:** If 1 round fails → write diagnostic, not another patch.

## L1 — Config Governance

- CoA lives in `config/coa/<name>_v<N>.json` (never hardcoded)
- Validated by `src/fde/config/coa.py:CoaConfig` (Pydantic)
- Integrity checks: duplicate codes, unknown rule codes, duplicate aliases
- Every manifest records `coa_version` + `config_hash`

## L2 — Contract

- `HandoffManifest` additive-only (semver)
- Grain models frozen (Pydantic `model_config = {"frozen": True}`)
- `MappingEvidence` enforces `fuzzy+approval` requires approver+date
- `data_provenance` Literal: `synthetic` | `real_anonymized`

## L3 — Pipeline (8 stages)

Reader → Cleaner → Mapper → Validator → Derivation → Output → Report → Gate
Every stage quarantines items or stops on run errors. Nothing silent.

## L4 — Observability

- `outputs/<run_id>/input_fingerprint.json` — input hash, config hash, engine version
- `outputs/<run_id>/manifest.json` — includes `coa_version`, `config_hash`
- **Rule:** `repr()` in all diagnostics, never `[:60]` truncation for debugging
- `data_provenance` asserted in report rendering

## L5 — Process Rules

1. **Proved it works** — `assert new in file` after every write, never `print("patched")`
2. **1-hour = 1 diagnostic** — after 1 failed round, write diagnostic
3. **Isolated test before integration** — test mapper before pipeline
4. **Config vs code** — same behavior = config problem, not code
5. **Fresh file before debug** — clear `__pycache__`, verify with `diff`
6. **Trace, don't guess** — `assert "new_string" in s`, not `print("done")`

## Master Risk Register (COSO-mapped)

| COSO | Risk | Likelihood | Impact | Defense |
|---|---|---|---|---|
| Strategic | Scope creep | Medium | High | Status board + gates |
| Strategic | Over-relying on synthetic | High | Critical | `data_provenance` flag |
| Operational | Silent patch skip | Happened | High | `dev/patch.py` ✅ |
| Operational | Shell/zsh fragility | Happened | Medium | Small-block rule ✅ |
| Operational | Config drift | Happened | High | COA JSON + version ✅ |
| Operational | Display truncation | Happened | High | `repr()` in diag ✅ |
| Operational | Stale bytecode | Possible | Medium | `__pycache__` clear |
| Data | Fuzzy auto-apply | Prevented | Critical | `needs_approval` ✅ |
| Data | Silent drop | Prevented | Critical | Quarantine table ✅ |
| Data | Truncated label | Happened | High | Prefix match + exact ✅ |
| Data | Unicode chars | Possible | High | `_normalize()` ✅ |
| Data | Units confusion | Possible | Critical | `units` in metadata 🟡 |
| Data | Sign convention | Possible | High | `measure_type` 🟡 |
| Compliance | Real-data leak | Prevented | Critical | `.gitignore` 🟡 |
| Compliance | Synthetic in real report | Prevented | Critical | Report assertion ✅ |
| Model | Restatement loss | Possible | High | `supersedes_run_id` ✅ |

## 4 Pre-Built Defenses (built today)

1. **Fuzz harness** — inject truncations, NBSP, em-dash, locale comma into real file → assert match-or-quarantine
2. **Golden-file regression** — lock current 158 rows, assert future runs unchanged
3. **Structural diff** — COA v1 vs v2 → assert only expected accounts changed
4. **Cross-statement reconciliation** — Phase 2 (A=L+E, cash tie)

## DAMA-DMBOK Coverage

| Area | Current | Action |
|---|---|---|
| Data Quality | ✅ Strong | Continue |
| Data Lineage | 🟡 Good | Add `coa_version`, `config_hash` |
| Data Provenance | ✅ Enforced | Assert in report |
| Metadata | ✅ Good | CoA Pydantic ✅ |
| Data Security | 🟡 Basic | Encrypt map key |
| Reference Data (CoA) | ✅ Fixed | Version-controlled JSON ✅ |
| Master Data | ✅ Anonymization | Stable IDs |
| Data Integration | ✅ Strong | Continue |
| Doc Management | ✅ Good | Auto-gen changelog |


---

## Test Quality Rules (TQ1-TQ4)

### TQ1: Every pytest.raises must use `match=`
❌ Bad:  `with pytest.raises(Exception): ...`
✅ Good: `with pytest.raises(Exception, match="exact_substring"): ...`

**Why:** Tests can pass for the WRONG reason. `match=` forces failure
to be for the stated reason. Catches bad test input, schema drift,
and validator order changes.

### TQ2: Each test isolates ONE concern
❌ Bad:  `test_validation()` — tests 5 different things
✅ Good: `test_short_field_rejected()`, `test_model_validator_fires()`,
         `test_valid_input_passes()`

### TQ3: Validator order documentation
When testing cross-field validators, verify the input passes all
field-level validators first. Otherwise the test is testing the
field validator, not the model validator.

### TQ4: Positive AND negative cases
Every validator should have:
- Positive test (valid input → passes)
- Negative test (invalid input → fails with exact error)

**Incident log (2026-11-08):**
`test_cannot_determine_requires_low_confidence` failed because
`failure="test"` (4 chars) triggered field validator before model
validator could run. `match="cannot_determine"` caught this —
test failure was for the RIGHT reason (test was wrong, not code).

---

## Engine Modification Protocol

Engine layer (`src/fde/guards/`, `src/fde/pipeline/`) is FROZEN.

To modify:
1. Document reason (issue tracker)
2. Capture benchmark baseline: `python benchmarks/harness.py capture`
3. Make additive-only change
4. Run benchmark check: `python benchmarks/harness.py check`
5. If regression → REVERT
6. If clean → human approval required
7. Commit with `[ENGINE-CHANGE]` prefix

AI layer (`src/fde/ai/`) is OPEN.
To modify:
1. Write tests first (TDD)
2. Implement
3. Run agent tests
4. If green → commit

**Never mix engine + AI changes in one commit.**
