import json
from pathlib import Path
from src.fde.pipeline.output.fingerprint import write_fingerprint


def test_fingerprint_written(tmp_path):
    inp = tmp_path / "in.xlsx"
    inp.write_bytes(b"test")
    path = write_fingerprint(tmp_path / "out", inp, "cfg", "1.0.0")
    assert path.exists()
    data = json.loads(path.read_text())
    assert data["input_name"] == "in.xlsx"
    assert data["coa_version"] == "1.0.0"
    assert len(data["input_hash"]) == 64
    assert len(data["config_hash"]) == 64


def test_fingerprint_deterministic(tmp_path):
    inp = tmp_path / "in.xlsx"
    inp.write_bytes(b"same")
    p1 = write_fingerprint(tmp_path / "o1", inp, "cfg", "1.0.0")
    p2 = write_fingerprint(tmp_path / "o2", inp, "cfg", "1.0.0")
    d1 = json.loads(p1.read_text())
    d2 = json.loads(p2.read_text())
    assert d1["input_hash"] == d2["input_hash"]
    assert d1["config_hash"] == d2["config_hash"]
