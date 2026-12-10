"""Run one golden case. Per-agent executors (Guardian today, others Week 4 sessions 2-4)."""
import time
import tempfile
from datetime import date
from pathlib import Path

import polars as pl

from src.fde.ai.eval.case import GoldenCase, CaseResult


def run_case(case: GoldenCase) -> CaseResult:
    dispatcher = {
        "guardian": _run_guardian,
        "triage": _run_triage,
        "coa_drafter": _run_coa_drafter,
        "diagnostician": _run_diagnostician,
        "explainer": _run_explainer,
    }
    if case.agent not in dispatcher:
        return CaseResult(
            case_id=case.case_id, agent=case.agent, passed=False,
            reason=f"Agent {case.agent} executor not yet implemented (Week 4 Session 2+)",
        )
    return dispatcher[case.agent](case)


def _run_guardian(case: GoldenCase) -> CaseResult:
    from src.fde.ai.guardian import Guardian, CheckStatus

    start = time.perf_counter()

    # Build ledger from inline rows
    rows = case.input["ledger_rows"]
    schema = {
        "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
        "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
    }
    normalized = []
    for i, r in enumerate(rows):
        normalized.append({
            "entity": r.get("entity", "E"),
            "period": date.fromisoformat(r.get("period", "2024-12-31")),
            "account_code": r["account_code"],
            "amount_minor": r["amount_minor"],
            "measure_type": r.get("measure_type", "flow"),
            "source_row": r.get("source_row", i + 1),
        })
    df = pl.DataFrame(normalized, schema=schema)

    with tempfile.TemporaryDirectory() as tmp:
        ledger_path = Path(tmp) / "ledger.parquet"
        df.write_parquet(ledger_path)

        verdict = Guardian().validate(
            ledger_path=ledger_path,
            run_id=case.case_id,
            check_type=case.input["check_type"],
            section_map=case.input.get("section_map"),
        )

    latency_ms = (time.perf_counter() - start) * 1000

    # Compare against expected
    expected_verdict = case.expected.get("verdict")
    actual_verdict = verdict.verdict.value
    verdict_match = (actual_verdict == expected_verdict)

    # Check specific failures expected
    expected_failed = set(case.expected.get("failed_checks", []))
    actual_failed = {c.name for c in verdict.checks if c.status == CheckStatus.FAIL}
    failed_match = expected_failed.issubset(actual_failed)

    passed = verdict_match and failed_match
    reason = ""
    if not verdict_match:
        reason = f"verdict {actual_verdict} != expected {expected_verdict}"
    elif not failed_match:
        reason = f"missing failed checks: {expected_failed - actual_failed}"

    return CaseResult(
        case_id=case.case_id,
        agent="guardian",
        passed=passed,
        reason=reason,
        latency_ms=round(latency_ms, 2),
        actual_output={
            "verdict": actual_verdict,
            "failed_checks": sorted(actual_failed),
        },
    )


def _run_triage(case):
    import json
    import tempfile
    import polars as pl
    from datetime import date
    from src.fde.ai.triage_agent import TriageAgent
    from src.fde.config import load_coa

    start = time.perf_counter()

    # Build quarantine parquet
    rows = case.input.get("quarantine_rows", [])
    schema = {
        "run_id": pl.Utf8, "source_row": pl.Int64, "source_label": pl.Utf8,
        "method": pl.Utf8, "top_candidate": pl.Utf8, "top_score": pl.Float64,
        "candidates_json": pl.Utf8, "reason": pl.Utf8,
    }
    normalized = []
    for i, r in enumerate(rows):
        normalized.append({
            "run_id": case.case_id,
            "source_row": r.get("source_row", i + 1),
            "source_label": r.get("source_label", ""),
            "method": r.get("method", "unresolved"),
            "top_candidate": r.get("top_candidate"),
            "top_score": float(r["top_score"]) if r.get("top_score") is not None else None,
            "candidates_json": "[]",
            "reason": r.get("reason", "unresolved"),
        })
    df = pl.DataFrame(normalized, schema=schema) if normalized else pl.DataFrame(schema=schema)

    coa = load_coa(case.input.get("coa_path", "config/coa/coca_cola_v1.json"))

    with tempfile.TemporaryDirectory() as tmp:
        q_path = Path(tmp) / "quarantine.parquet"
        df.write_parquet(q_path)

        trace_path = None
        if case.input.get("trace_events"):
            trace_path = Path(tmp) / "trace.jsonl"
            trace_path.write_text(
                "\n".join(json.dumps(e) for e in case.input["trace_events"])
            )

        agent = TriageAgent()
        report = agent.triage(
            run_id=case.case_id,
            quarantine_path=q_path,
            coa=coa,
            trace_path=trace_path,
        )

    latency_ms = (time.perf_counter() - start) * 1000
    actual_types = sorted([e.issue_type for e in report.entries])

    # Expected handling
    if case.expected.get("empty"):
        passed = len(report.entries) == 0
        reason = "" if passed else f"expected 0, got {len(report.entries)}"
    elif case.tolerance.get("allow_any_type"):
        valid = {"mapping_miss", "data_quality", "standard_change", "engine_bug", "unknown"}
        passed = all(t in valid for t in actual_types) and len(actual_types) == len(case.input.get("quarantine_rows", []))
        reason = "" if passed else f"invalid types: {[t for t in actual_types if t not in valid]}"
    else:
        expected_sorted = sorted(case.expected.get("issue_types", []))
        passed = actual_types == expected_sorted
        reason = "" if passed else f"{actual_types} != {expected_sorted}"

    # LLM cases cost ~$0.0002, others zero
    cost = 0.0002 if case.tolerance.get("llm_used") else 0.0

    return CaseResult(
        case_id=case.case_id,
        agent="triage",
        passed=passed,
        reason=reason,
        latency_ms=round(latency_ms, 2),
        cost_usd=cost,
        actual_output={"issue_types": actual_types},
    )


def _run_coa_drafter(case):
    from src.fde.ai.coa_drafter import COADrafter
    from src.fde.config import load_coa

    start = time.perf_counter()

    labels = case.input["labels"]
    coa = load_coa(case.input.get("coa_path", "config/coa/coca_cola_v1.json"))

    drafter = COADrafter()
    draft = drafter.draft(labels=labels, existing_coa=coa, source_file=case.case_id)

    latency_ms = (time.perf_counter() - start) * 1000

    # Evaluate expectations
    checks = []
    if "total" in case.expected:
        checks.append(len(draft.entries) == case.expected["total"])
    if "resolved_count" in case.expected:
        resolved = sum(1 for e in draft.entries if e.suggested_code and not e.cannot_determine)
        checks.append(resolved == case.expected["resolved_count"])
    if "unresolved_count" in case.expected:
        unresolved = sum(1 for e in draft.entries if e.cannot_determine)
        checks.append(unresolved == case.expected["unresolved_count"])
    if "status" in case.expected:
        checks.append(draft.status == case.expected["status"])
    if "min_resolved" in case.expected:
        resolved = sum(1 for e in draft.entries if e.suggested_code and not e.cannot_determine)
        checks.append(resolved >= case.expected["min_resolved"])
    if "min_unresolved" in case.expected:
        unresolved = sum(1 for e in draft.entries if e.cannot_determine)
        checks.append(unresolved >= case.expected["min_unresolved"])
    if "all_codes_valid" in case.expected and case.expected["all_codes_valid"]:
        valid_codes = {a.code for a in coa.accounts}
        bad = [e.suggested_code for e in draft.entries
               if e.suggested_code and e.suggested_code not in valid_codes]
        checks.append(len(bad) == 0)

    passed = all(checks)
    reason = ""
    if not passed:
        reason = f"{sum(checks)}/{len(checks)} checks passed. stats={draft.stats}"

    cost = 0.001 if case.tolerance.get("llm_used") else 0.0

    return CaseResult(
        case_id=case.case_id,
        agent="coa_drafter",
        passed=passed,
        reason=reason,
        latency_ms=round(latency_ms, 2),
        cost_usd=cost,
        actual_output={"stats": draft.stats},
    )


def _run_diagnostician(case):
    """Diagnostician: LLM proposes diagnosis from Guardian verdict."""
    import tempfile
    from datetime import date
    import polars as pl
    from src.fde.ai.guardian import Guardian, CheckStatus
    from src.fde.ai.diagnostician import Diagnostician

    start = time.perf_counter()

    # Build ledger that will trigger expected Guardian failure
    rows = case.input["ledger_rows"]
    schema = {"entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
              "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64}
    normalized = [{
        "entity": "E", "period": date(2024, 12, 31),
        "account_code": r["account_code"], "amount_minor": r["amount_minor"],
        "measure_type": r.get("measure_type", "flow"), "source_row": i + 1,
    } for i, r in enumerate(rows)]
    df = pl.DataFrame(normalized, schema=schema)

    with tempfile.TemporaryDirectory() as tmp:
        ledger_path = Path(tmp) / "ledger.parquet"
        df.write_parquet(ledger_path)
        verdict = Guardian().validate(
            ledger_path=ledger_path, run_id=case.case_id,
            check_type=case.input.get("check_type", "pnl"),
            section_map=case.input.get("section_map"),
        )

        if verdict.verdict != CheckStatus.FAIL:
            return CaseResult(
                case_id=case.case_id, agent="diagnostician", passed=False,
                reason=f"Guardian {verdict.verdict.value}, expected FAIL",
            )

        try:
            diag_result = Diagnostician().diagnose(verdict)
        except Exception as e:
            return CaseResult(
                case_id=case.case_id, agent="diagnostician", passed=False,
                reason=f"Diagnostician failed: {e}",
            )

    latency_ms = (time.perf_counter() - start) * 1000

    # Handle new DiagnosisResult (either diagnosis or failure)
    if diag_result.diagnosis is None:
        # Failure path
        actual_reason = diag_result.failure.reason if diag_result.failure else "unknown"
        if case.expected.get("expect_failure"):
            expected_reason = case.expected.get("failure_reason")
            passed = (expected_reason is None or expected_reason == actual_reason)
            return CaseResult(
                case_id=case.case_id, agent="diagnostician", passed=passed,
                reason="" if passed else f"expected {expected_reason}, got {actual_reason}",
                latency_ms=round(latency_ms, 2),
                cost_usd=diag_result.total_cost_usd,
                actual_output={"failure_reason": actual_reason},
            )
        return CaseResult(
            case_id=case.case_id, agent="diagnostician", passed=False,
            reason=f"Unexpected failure: {actual_reason}",
            latency_ms=round(latency_ms, 2),
            cost_usd=diag_result.total_cost_usd,
            actual_output={"failure_reason": actual_reason},
        )

    # Success path
    d = diag_result.diagnosis
    checks = []
    if "min_confidence" in case.expected:
        checks.append(d.confidence >= case.expected["min_confidence"])
    if "max_confidence" in case.expected:
        checks.append(d.confidence <= case.expected["max_confidence"])
    if "must_have_evidence" in case.expected and case.expected["must_have_evidence"]:
        checks.append(len(d.evidence) >= 1)
    if "cannot_determine" in case.expected:
        checks.append(d.cannot_determine == case.expected["cannot_determine"])

    passed = all(checks) if checks else True
    reason = "" if passed else f"{sum(checks)}/{len(checks)} checks. root_cause='{d.root_cause[:60]}'"

    return CaseResult(
        case_id=case.case_id, agent="diagnostician", passed=passed,
        reason=reason, latency_ms=round(latency_ms, 2),
        cost_usd=diag_result.total_cost_usd,
        actual_output={
            "confidence": d.confidence,
            "root_cause": d.root_cause[:100],
            "attempts": len(diag_result.attempts),
        },
    )


def _run_explainer(case):
    """Explainer: narrative from run artifacts. Refusal + anti-hallucination tests."""
    import tempfile, json
    from datetime import date
    import polars as pl
    from src.fde.ai.process_explainer import ProcessExplainer

    start = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp)

        # empty_dir = true → leave directory empty (test graceful "no artifacts")
        if not case.input.get("empty_dir"):
            (out_dir / "manifest.json").write_text(json.dumps({
                "run_id": case.case_id, "gate": case.input.get("gate", "PASS"),
                "entity": case.input.get("entity", "TEST_ENTITY"),
                "period_range": [case.input.get("period", "2024-12-31")] * 2,
                "data_provenance": "synthetic",
                "row_counts": {"detail": case.input.get("row_count", 10)},
            }))

            fs_scope = case.input.get("factsheet_scope", "single_period")
            periods = (["2024-12-31"] if fs_scope == "single_period"
                       else ["2020-12-31", "2021-12-31", "2022-12-31"])
            (out_dir / "factsheet.json").write_text(json.dumps({
                "run_id": case.case_id, "entity": case.input.get("entity", "TEST_ENTITY"),
                "period": case.input.get("period", "2024-12-31"),
                "scope": fs_scope, "periods_included": periods,
                "provenance": "synthetic", "numbers": {"CF_OP": 100000, "CF_NET": 50000},
                "row_count": case.input.get("row_count", 10), "quarantine_count": 0,
            }))

            (out_dir / "trace.jsonl").write_text(
                json.dumps({"event": "stage_end", "stage": "read", "elapsed_ms": 10.0, "rows_out": 10}) + "\n" +
                json.dumps({"event": "run_end", "gate": case.input.get("gate", "PASS")})
            )

        # Mock LLM if case provides a mocked response
        llm = None
        if "mock_llm_response" in case.input:
            class MockLLM:
                def __init__(self, content):
                    self.content = content
                def chat(self, **kwargs):
                    return {
                        "content": self.content,
                        "tokens_in": 0,
                        "tokens_out": 0,
                        "cost_usd": 0.0,
                    }
            llm = MockLLM(json.dumps(case.input["mock_llm_response"]))

        explainer = ProcessExplainer(llm=llm)
        result = explainer.explain(case.case_id, out_dir)

    latency_ms = (time.perf_counter() - start) * 1000

    checks = []
    if "refused" in case.expected:
        checks.append(result.get("refused", False) == case.expected["refused"])
    if "fallback" in case.expected:
        checks.append(result.get("fallback", False) == case.expected["fallback"])
    if "max_confidence" in case.expected:
        checks.append(result["confidence"] <= case.expected["max_confidence"])
    if "min_confidence" in case.expected:
        checks.append(result["confidence"] >= case.expected["min_confidence"])
    if "narrative_contains" in case.expected:
        checks.append(case.expected["narrative_contains"] in result["narrative_md"])
    if "narrative_not_contains" in case.expected:
        checks.append(case.expected["narrative_not_contains"] not in result["narrative_md"])

    passed = all(checks) if checks else True
    reason = "" if passed else f"{sum(checks)}/{len(checks)} checks"
    if not passed:
        reason += f" | conf={result['confidence']}, fallback={result.get('fallback')}"

    return CaseResult(
        case_id=case.case_id, agent="explainer", passed=passed,
        reason=reason, latency_ms=round(latency_ms, 2),
        cost_usd=result.get("llm_cost_usd", 0.0),
        actual_output={"confidence": result["confidence"], "fallback": result.get("fallback", False)},
    )
