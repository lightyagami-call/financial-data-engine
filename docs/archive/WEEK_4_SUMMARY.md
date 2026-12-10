# Week 4 Summary — Eval Framework

**Date**: 2026-11-10  
**Total cases**: 38  
**Pass rate**: 100.0%  
**Total cost**: $0.0039  
**Total latency**: 111119ms  

## Per-Agent Results

| Agent | Passed | Accuracy | Cost | Latency | Deterministic |
|---|---|---|---|---|---|
| guardian | 8/8 | 100.0% | $0.0000 | 27ms | ✅ Yes |
| triage | 8/8 | 100.0% | $0.0002 | 3886ms | Mixed (LLM) |
| coa_drafter | 8/8 | 100.0% | $0.0030 | 34878ms | Mixed (LLM) |
| diagnostician | 6/6 | 100.0% | $0.0006 | 54421ms | Mixed (LLM) |
| explainer | 8/8 | 100.0% | $0.0001 | 17907ms | Mixed (LLM) |

## Architectural Contracts

- **DiagnosisResult**: diagnosis OR failure (never silent None)
- **DiagnosisFailure**: explicit reason enum + raw output + validation error
- **GoldenCase**: extra='forbid' + per-agent allowed input keys (invalid rejected at load)
- **RetryPolicy**: bounded (max 2 attempts, $0.001 budget cap)
- **MappingEvidence**: fuzzy+approval requires approver+date

## Coverage Gaps (documented, not tested)

- Multi-language labels (Hindi, Marathi) — no i18n coverage
- Concurrent runs — race conditions untested
- Expired waiver scenarios — governance not exercised
- Malicious input (SQL injection, huge strings) — security not tested
- Partial-file corruption — recovery not tested
- Zero-byte files — edge case
- Real production data — synthetic + benchmark only

## Baseline (for Week 5 comparison)

When Week 5 security changes land, re-run eval and compare:

```bash
python dev/eval.py  # must stay 38/38
```

Any regression = breaking change. Any cost increase = performance regression.
