"""Master Registry — central catalog (L1.5). Sources, COA versions, runs."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    input_hash TEXT NOT NULL UNIQUE,
    provenance TEXT NOT NULL,
    data_type TEXT NOT NULL,
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coa_versions (
    version TEXT PRIMARY KEY,
    config_hash TEXT NOT NULL,
    account_count INTEGER NOT NULL,
    rule_count INTEGER NOT NULL,
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    coa_version TEXT NOT NULL,
    gate TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    quarantine_count INTEGER NOT NULL,
    registered_at TEXT NOT NULL,
    FOREIGN KEY (source_id) REFERENCES sources(source_id),
    FOREIGN KEY (coa_version) REFERENCES coa_versions(version)
);
"""


class Registry:
    def __init__(self, path="registry/registry.db"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)

    def _now(self):
        return datetime.now(timezone.utc).isoformat()

    def register_source(self, source_id, filename, input_hash, provenance, data_type):
        self.conn.execute(
            "INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?,?)",
            (source_id, filename, input_hash, provenance, data_type, self._now()),
        )
        self.conn.commit()

    def register_coa(self, version, config_hash, account_count, rule_count):
        self.conn.execute(
            "INSERT OR IGNORE INTO coa_versions VALUES (?,?,?,?,?)",
            (version, config_hash, account_count, rule_count, self._now()),
        )
        self.conn.commit()

    def register_run(self, run_id, source_id, coa_version, gate,
                     row_count, quarantine_count):
        self.conn.execute(
            "INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?)",
            (run_id, source_id, coa_version, gate,
             row_count, quarantine_count, self._now()),
        )
        self.conn.commit()

    def list_sources(self):
        return self.conn.execute("SELECT * FROM sources").fetchall()

    def list_coa_versions(self):
        return self.conn.execute("SELECT * FROM coa_versions").fetchall()

    def list_runs(self):
        return self.conn.execute("SELECT * FROM runs").fetchall()

    def runs_by_coa(self, version):
        return self.conn.execute(
            "SELECT * FROM runs WHERE coa_version = ?", (version,),
        ).fetchall()

    def source_for_run(self, run_id):
        """Lineage: which file produced this run."""
        return self.conn.execute(
            "SELECT s.* FROM sources s JOIN runs r ON s.source_id = r.source_id "
            "WHERE r.run_id = ?", (run_id,),
        ).fetchone()

    def stats(self):
        return {
            "sources": len(self.list_sources()),
            "coa_versions": len(self.list_coa_versions()),
            "runs": len(self.list_runs()),
        }

    def verify(self):
        """Full check: FK integrity, orphan runs, missing sources."""
        issues = []
        sources = {r[0] for r in self.list_sources()}
        coas = {r[0] for r in self.list_coa_versions()}
        runs = self.list_runs()
        for run in runs:
            run_id, src_id, coa_ver = run[0], run[1], run[2]
            if src_id not in sources:
                issues.append(f"Run {run_id}: orphan source_id={src_id}")
            if coa_ver not in coas:
                issues.append(f"Run {run_id}: orphan coa_version={coa_ver}")
        # Orphan sources (registered but never used in a run)
        used_sources = {r[1] for r in runs}
        orphan_sources = sources - used_sources
        # Orphan COAs
        used_coas = {r[2] for r in runs}
        orphan_coas = coas - used_coas
        return {
            "valid": len(issues) == 0,
            "issues": issues,
            "orphan_sources": sorted(orphan_sources),
            "orphan_coas": sorted(orphan_coas),
            "counts": self.stats(),
        }

    def clear(self, what="all"):
        """Clear registry. what='all'|'runs'|'sources'|'coa'."""
        if what in ("all", "runs"):
            self.conn.execute("DELETE FROM runs")
        if what in ("all", "sources"):
            self.conn.execute("DELETE FROM sources")
        if what in ("all", "coa"):
            self.conn.execute("DELETE FROM coa_versions")
        self.conn.commit()

    def close(self):
        self.conn.close()
