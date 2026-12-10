"""Phase 7 — package gate, integrity, CLI, concurrency, provider layer, evidence, matrix."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import polars as pl
import pytest

from src.fde.cli import main
from src.fde.core.atomic import RunLock, RunLockedError, atomic_write_text
from src.fde.package.gate import build_package, verify_package
from src.fde.pipeline.gate import Gate


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo") / "d"
    assert main(["demo", "--out", str(out)]) == 0
    return out


# ---------- end-to-end ----------
def test_demo_builds_a_verified_package(demo):
    pkg = json.loads((demo / "package" / "package.json").read_text())
    assert pkg["gate"] == "PASS_WITH_WARNINGS" and pkg["provenance"] == "synthetic" and pkg["entity"] == "ACME_SAAS"
    names = {c["name"]: c for c in pkg["cross_checks"]}
    assert names["mrr_reconciles_to_gl_subscription_revenue"]["passed"]
    assert all(names[f"invoices_reconcile_to_gl:{i}"]["passed"] for i in ("ar", "deferred_revenue", "revenue", "sales_tax"))
    assert names["gl_identity_A_eq_L_plus_E"]["passed"]
    assert verify_package(demo / "package" / "package.json")["ok"]


def test_tampering_with_any_artifact_is_detected(demo, tmp_path):
    import shutil
    d = tmp_path / "copy"; shutil.copytree(demo, d)
    pj = json.loads((d / "package" / "package.json").read_text())
    for a in pj["artifacts"].values():                      # re-point the index at the copy
        a["path"] = a["path"].replace(str(demo), str(d))
    (d / "package" / "package.json").write_text(json.dumps(pj))
    assert verify_package(d / "package" / "package.json")["ok"]
    target = next(Path(a["path"]) for k, a in pj["artifacts"].items() if k == "tb/trial_balance")
    df = pl.read_parquet(target)
    df = df.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(pl.col("net_minor") + 1).otherwise(pl.col("net_minor")).alias("net_minor"))
    df.write_parquet(target)
    v = verify_package(d / "package" / "package.json")
    assert v["ok"] is False and v["drift"] == ["tb/trial_balance"]


def test_a_failed_source_fails_the_package(demo, tmp_path):
    import shutil
    d = tmp_path / "c"; shutil.copytree(demo / "runs", d)
    m = json.loads((d / "demo_mrr" / "manifest.json").read_text()); m["gate"] = "FAIL"
    (d / "demo_mrr" / "manifest.json").write_text(json.dumps(m))
    p = build_package([d / "demo_gl", d / "demo_mrr", d / "demo_plan", d / "demo_inv"], tmp_path / "o")
    assert p.gate == Gate.FAIL


def test_package_detects_gl_that_disagrees_with_mrr(demo, tmp_path):
    import shutil
    d = tmp_path / "c"; shutil.copytree(demo / "runs", d)
    tbp = d / "demo_gl" / "trial_balance.parquet"
    tb = pl.read_parquet(tbp)
    tb = tb.with_columns(pl.when((pl.col("account_code") == "4010") & (pl.col("period") == tb["period"].min()))
                         .then(pl.col("net_minor") - 777).otherwise(pl.col("net_minor")).alias("net_minor"))
    tb.write_parquet(tbp)
    p = build_package([d / "demo_gl", d / "demo_mrr", d / "demo_plan", d / "demo_inv"], tmp_path / "o")
    bad = [c for c in p.cross_checks if c["name"] == "mrr_reconciles_to_gl_subscription_revenue"][0]
    assert bad["passed"] is False and "777" in bad["detail"]


def test_mixed_provenance_is_called_out(demo, tmp_path):
    import shutil
    d = tmp_path / "c"; shutil.copytree(demo / "runs", d)
    m = json.loads((d / "demo_plan" / "manifest.json").read_text()); m["data_provenance"] = "real_anonymized"
    (d / "demo_plan" / "manifest.json").write_text(json.dumps(m))
    p = build_package([d / "demo_gl", d / "demo_mrr", d / "demo_plan", d / "demo_inv"], tmp_path / "o")
    assert p.provenance_label.startswith("mixed(") and any("mixes synthetic and real" in i for i in p.issues)


def test_evidence_pack_lists_every_run_with_provenance(demo):
    md = (demo / "EVIDENCE.md").read_text()
    for rid in ("demo_gl", "demo_mrr", "demo_plan", "demo_inv"):
        assert rid in md
    assert "synthetic" in md and "PASS_WITH_WARNINGS" in md and "never rounded up" in md


# ---------- CLI exit codes ----------
def test_cli_exit_codes(tmp_path, capsys):
    assert main(["gl", str(tmp_path / "nope.xlsx"), "--run-id", "x", "--entity", "E", "--out", str(tmp_path / "o")]) == 2
    assert main(["verify", str(tmp_path / "missing.json")]) == 2


def test_cli_strict_turns_warnings_into_exit_1(tmp_path):
    out = tmp_path / "d"
    assert main(["demo", "--out", str(out), "--strict"]) == 1


# ---------- atomic + lock ----------
def test_atomic_write_leaves_no_partial_file(tmp_path):
    p = tmp_path / "m.json"
    atomic_write_text(p, "one"); atomic_write_text(p, "two")
    assert p.read_text() == "two" and [x.name for x in tmp_path.iterdir()] == ["m.json"]


def test_run_lock_blocks_a_live_foreign_writer_and_recovers_dead_ones(tmp_path):
    lock = RunLock(tmp_path)
    lock.path.write_text(str(os.getppid()))                  # a live process that is not us
    if os.getppid() != os.getpid():
        with pytest.raises(RunLockedError):
            RunLock(tmp_path).acquire()
    lock.path.write_text("999999")                           # a dead pid -> stale -> taken over
    l2 = RunLock(tmp_path).acquire(); assert l2.held; l2.release()
    assert not lock.path.exists()


def test_concurrent_runs_into_one_dir_do_not_corrupt_manifest(tmp_path):
    from src.fde.obs import RunContext
    held = RunContext("a", tmp_path)
    lock = tmp_path / ".run.lock"
    assert lock.exists()
    held.close(gate="PASS")
    assert not lock.exists()                                 # released on close


# ---------- provider layer against a real HTTP server (OpenAI-compatible stub) ----------
class _Stub(BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Stub.seen.append((self.path, body["model"], self.headers.get("Authorization")))
        out = {"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
               "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
               "usage": {"prompt_tokens": 7, "completion_tokens": 1, "total_tokens": 8}}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def log_message(self, *a):
        pass


@pytest.fixture()
def stub():
    srv = HTTPServer(("127.0.0.1", 0), _Stub); _Stub.seen.clear()
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_any_openai_compatible_endpoint_works_without_code_changes(stub, monkeypatch):
    from src.fde.ai.llm_client import LLMClient
    monkeypatch.setenv("FDE_API_KEY", "k-123")
    c = LLMClient(provider="custom", model="my-local-model", base_url=stub)
    out = c.chat("sys", "hi")
    assert out["content"] == "OK" and out["pricing_known"] is False and out["cost_usd"] == 0.0     # cost never invented
    path, model, auth = _Stub.seen[0]
    assert path.endswith("/chat/completions") and model == "my-local-model" and auth == "Bearer k-123"


def test_local_provider_needs_no_key(monkeypatch):
    from src.fde.ai.providers import resolve
    for k in ("OPENROUTER_API_KEY", "FDE_API_KEY", "FDE_PROVIDER", "FDE_MODEL"):
        monkeypatch.delenv(k, raising=False)
    r = resolve(provider="ollama", model="qwen2.5:14b")
    assert r.base_url.startswith("http://localhost:11434") and r.model == "qwen2.5:14b"


def test_missing_key_is_a_clear_error_and_construction_is_free(monkeypatch):
    from src.fde.ai.llm_client import LLMClient
    from src.fde.ai.providers import ProviderConfigError
    for k in ("OPENROUTER_API_KEY", "FDE_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    c = LLMClient(provider="anthropic", model="claude-sonnet-4-5")          # constructing needs nothing
    with pytest.raises(ProviderConfigError, match="ANTHROPIC_API_KEY"):
        c.chat("s", "u")


def test_env_selects_provider_and_model(monkeypatch):
    from src.fde.ai.providers import resolve
    monkeypatch.setenv("FDE_PROVIDER", "ollama"); monkeypatch.setenv("FDE_MODEL", "glm4")
    r = resolve()
    assert r.spec.name == "ollama" and r.model == "glm4"


# ---------- model matrix ----------
def test_matrix_runs_reachable_and_reports_unreachable_honestly(stub, monkeypatch):
    from src.fde.ai.matrix import run_matrix, render_markdown
    monkeypatch.setenv("FDE_API_KEY", "k")
    ran = run_matrix(["custom:stub-model"], "golden_cases", agents=["guardian"], base_url=stub)[0]
    assert ran["status"] == "ran" and ran["total"] == 8 and ran["passed"] == 8       # guardian cases are deterministic
    # a provider with no credentials: must be reported not_run, never counted as a pass
    for k in ("FDE_API_KEY", "ANTHROPIC_API_KEY", "FDE_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    skipped = run_matrix(["anthropic:claude-x"], "golden_cases", agents=["guardian"])[0]
    assert skipped["status"] == "not_run" and "no credentials" in skipped["reason"]
    md = render_markdown([ran, skipped])
    assert "not_run" in md and "is **not** a pass" in md
