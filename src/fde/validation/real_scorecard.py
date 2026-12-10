from dataclasses import dataclass, field
from datetime import date
from typing import Optional
from src.fde.validation.golden_sample import GoldenSamplePlan, CellStatus


@dataclass
class RealScorecard:
    run_id: str
    input_file: str
    data_provenance: str
    period_range: tuple
    gate_before_human: str
    ledger_rows: int = 0
    quarantine_rows: int = 0
    cell_fixes: int = 0
    sample_total: int = 0
    sample_verified: int = 0
    sample_match: int = 0
    sample_mismatch: int = 0
    sample_suspicious: int = 0
    sample_skipped: int = 0
    control_totals_checked: int = 0
    control_totals_matched: int = 0
    failures: list = field(default_factory=list)

    @property
    def accuracy_on_verified(self):
        return (self.sample_match / self.sample_verified) if self.sample_verified else 0.0

    def is_pass(self, min_verified=300):
        return self.sample_verified >= min_verified and self.sample_mismatch == 0

    def verify_cell(self, plan, source_row, actual_value, status, notes=""):
        plan.record_verification(source_row, actual_value, status=status, notes=notes)
        self.sample_verified = sum(1 for c in plan.cells if c.status in ("match", "mismatch", "suspicious"))
        self.sample_match = sum(1 for c in plan.cells if c.status == "match")
        self.sample_mismatch = sum(1 for c in plan.cells if c.status == "mismatch")
        self.sample_suspicious = sum(1 for c in plan.cells if c.status == "suspicious")
        self.sample_skipped = sum(1 for c in plan.cells if c.status == "skipped")
        self.sample_total = plan.cell_count

    def record_control_total(self, matched):
        self.control_totals_checked += 1
        if matched: self.control_totals_matched += 1
