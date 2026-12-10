import pytest
from src.fde.registry import Registry


@pytest.fixture
def reg(tmp_path):
    return Registry(str(tmp_path / "r.db"))


def test_register_source(reg):
    reg.register_source("src1", "f.xlsx", "hash1", "real_anonymized", "pnl")
    rows = reg.list_sources()
    assert len(rows) == 1
    assert rows[0][1] == "f.xlsx"


def test_register_coa(reg):
    reg.register_coa("1.0.0", "cfghash", 17, 7)
    rows = reg.list_coa_versions()
    assert len(rows) == 1


def test_register_run(reg):
    reg.register_source("src1", "f.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_run("run1", "src1", "1.0.0", "PASS", 158, 0)
    rows = reg.list_runs()
    assert len(rows) == 1
    assert rows[0][3] == "PASS"


def test_idempotent(reg):
    reg.register_source("src1", "f.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_source("src1", "f.xlsx", "h1", "real_anonymized", "pnl")
    assert len(reg.list_sources()) == 1


def test_runs_by_coa(reg):
    reg.register_source("s1", "a.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_coa("1.1.0", "cf2", 18, 8)
    reg.register_run("r1", "s1", "1.0.0", "PASS", 158, 0)
    reg.register_run("r2", "s1", "1.1.0", "WARN", 154, 4)
    assert len(reg.runs_by_coa("1.0.0")) == 1
    assert len(reg.runs_by_coa("1.1.0")) == 1


def test_lineage(reg):
    reg.register_source("s1", "original.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_run("r1", "s1", "1.0.0", "PASS", 158, 0)
    src = reg.source_for_run("r1")
    assert src[1] == "original.xlsx"


def test_stats(reg):
    reg.register_source("s1", "f.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_run("r1", "s1", "1.0.0", "PASS", 158, 0)
    assert reg.stats() == {"sources": 1, "coa_versions": 1, "runs": 1}


def test_verify_clean(reg):
    reg.register_source("s1", "f.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_run("r1", "s1", "1.0.0", "PASS", 158, 0)
    v = reg.verify()
    assert v["valid"] is True


def test_clear_runs(reg):
    reg.register_source("s1", "f.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_run("r1", "s1", "1.0.0", "PASS", 158, 0)
    reg.clear("runs")
    assert len(reg.list_runs()) == 0
    assert len(reg.list_sources()) == 1


def test_clear_all(reg):
    reg.register_source("s1", "f.xlsx", "h1", "real_anonymized", "pnl")
    reg.register_coa("1.0.0", "cf1", 17, 7)
    reg.register_run("r1", "s1", "1.0.0", "PASS", 158, 0)
    reg.clear("all")
    assert reg.stats() == {"sources": 0, "coa_versions": 0, "runs": 0}
