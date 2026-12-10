"""Security module tests — redaction, audit, no PII leak."""
import json
from pathlib import Path

import pytest

from src.fde.ai.security.redaction import Redactor, RedactionMap
from src.fde.ai.security.audit_log import AuditLog
from src.fde.ai.security.safe_llm_client import SafeLLMClient
from src.fde.ai.security.provider import get_provider, CURRENT_PROVIDER, PROD_PROVIDERS


class _MockLLM:
    def __init__(self):
        self.last_prompt = None

    def chat(self, system, user, max_tokens=500):
        self.last_prompt = user
        return {
            "content": "mock response",
            "tokens_in": 10,
            "tokens_out": 5,
            "cost_usd": 0.0001,
        }


# --- Redaction ---

def test_redact_entity_unique():
    r = Redactor()
    out1, _ = r.redact("APPLE_INC reported", entities=["APPLE_INC"])
    assert "[ENTITY_01]" in out1
    assert "APPLE_INC" not in out1


def test_redact_entity_consistent():
    r = Redactor()
    out1, _ = r.redact("APPLE_INC data", entities=["APPLE_INC"])
    out2, _ = r.redact("APPLE_INC again", entities=["APPLE_INC"])
    assert "[ENTITY_01]" in out1
    assert "[ENTITY_01]" in out2  # same mapping


def test_redact_multiple_entities():
    r = Redactor()
    out, _ = r.redact("A vs B", entities=["A", "B"])
    assert "[ENTITY_01]" in out
    assert "[ENTITY_02]" in out


def test_redact_run_id():
    r = Redactor()
    out, _ = r.redact("run apple_cf_v1", run_ids=["apple_cf_v1"])
    assert "[RUN_01]" in out
    assert "apple_cf_v1" not in out


def test_redact_empty_entity_safe():
    r = Redactor()
    out, _ = r.redact("test", entities=["", None, "  "])
    assert out == "test"  # no changes


# --- Audit log ---

def test_audit_log_append(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.write({"event": "test", "value": 42})
    entries = log.read_all()
    assert len(entries) == 1
    assert entries[0]["value"] == 42
    assert "timestamp" in entries[0]


def test_audit_log_multiple(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.write({"event": "a"})
    log.write({"event": "b"})
    assert len(log.read_all()) == 2


# --- SafeLLMClient ---

def test_safe_client_redacts_before_call(tmp_path):
    mock = _MockLLM()
    log = AuditLog(tmp_path / "audit.jsonl")
    client = SafeLLMClient(inner=mock, redactor=Redactor(), audit_log=log)

    client.chat(
        system="test",
        user="APPLE_INC data: 100",
        redact_entities=["APPLE_INC"],
    )

    # Inner LLM saw redacted prompt
    assert mock.last_prompt is not None
    assert "[ENTITY_01]" in mock.last_prompt
    assert "APPLE_INC" not in mock.last_prompt


def test_safe_client_writes_audit(tmp_path):
    mock = _MockLLM()
    log = AuditLog(tmp_path / "audit.jsonl")
    client = SafeLLMClient(inner=mock, redactor=Redactor(), audit_log=log)

    client.chat(system="test", user="hello", redact_entities=[])

    entries = log.read_all()
    assert len(entries) == 1
    e = entries[0]
    assert e["event"] == "llm_call"
    assert "prompt_hash" in e
    assert "response_hash" in e
    assert len(e["prompt_hash"]) == 16  # sha256[:16]
    # No PII in audit
    assert "hello" not in json.dumps(e)


def test_safe_client_prompt_hash_deterministic(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    c1 = SafeLLMClient(inner=_MockLLM(), redactor=Redactor(), audit_log=log)
    c1.chat(system="test", user="same", redact_entities=[])
    c2 = SafeLLMClient(inner=_MockLLM(), redactor=Redactor(), audit_log=log)
    c2.chat(system="test", user="same", redact_entities=[])
    entries = log.read_all()
    assert entries[0]["prompt_hash"] == entries[1]["prompt_hash"]


# --- Provider ---

def test_provider_current_documented():
    p = get_provider("current")
    assert p.name == "deepseek-via-openrouter"
    assert p.no_training_clause is False  # dev only


def test_provider_prod_no_training():
    azure = get_provider("azure_eu")
    assert azure.no_training_clause is True
    assert azure.soc2_certified is True
    assert azure.gdpr_ready is True


def test_provider_invalid_raises():
    with pytest.raises(KeyError):
        get_provider("nonexistent")


def test_de_redact_reverses_entities():
    """LLM response with [ENTITY_01] gets de-redacted before returning."""
    r = Redactor()
    _, rmap = r.redact("APPLE_INC data", entities=["APPLE_INC"])
    out = rmap.de_redact("Analysis for [ENTITY_01] complete")
    assert out == "Analysis for APPLE_INC complete"


def test_de_redact_reverses_run_ids():
    r = Redactor()
    _, rmap = r.redact("run_123", run_ids=["run_123"])
    out = rmap.de_redact("Run [RUN_01] finished")
    assert out == "Run run_123 finished"


def test_safe_client_returns_de_redacted(tmp_path):
    """Full path: caller sees real names, LLM saw tokens."""
    class MockLLM:
        def __init__(self):
            self.last_prompt = None
        def chat(self, system, user, max_tokens=500):
            self.last_prompt = user
            # Simulate LLM echoing the [ENTITY_01] token
            return {
                "content": "Analysis for [ENTITY_01]: OK",
                "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.0,
            }

    mock = MockLLM()
    log = AuditLog(tmp_path / "audit.jsonl")
    client = SafeLLMClient(inner=mock, redactor=Redactor(), audit_log=log)

    result = client.chat(
        system="test",
        user="APPLE_INC data",
        redact_entities=["APPLE_INC"],
    )

    # Inner saw redacted prompt
    assert "APPLE_INC" not in mock.last_prompt
    assert "[ENTITY_01]" in mock.last_prompt
    # Caller sees de-redacted response
    assert "APPLE_INC" in result["content"]
    assert "[ENTITY_01]" not in result["content"]
