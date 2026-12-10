"""Guardian — deterministic validator. NO LLM. Blocks bad output."""
from pathlib import Path
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, Field

from src.fde.ai.factsheet import FactSheet


class CheckStatus(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


class GuardianCheck(BaseModel):
    name: str
    status: CheckStatus
    detail: str
    evidence: dict = Field(default_factory=dict)


class GuardianVerdict(BaseModel):
    verdict: CheckStatus
    checks: list[GuardianCheck]
    facts: FactSheet | None = None


class Guardian:
    """
    Deterministic validator. No LLM. Phase 1-2 checks consolidated.

    Checks:
    - coverage: row count
    - provenance: must be synthetic or real_anonymized
    - quarantine: < 10% threshold
    - A=L+E (if bs + section_map)
    - CF Math: Op+Inv+Fin=Net (if cf)
    """

    def __init__(self, tolerance_pct: float = 0.02,
                 quarantine_threshold: float = 0.10,
                 min_rows: int = 5):
        self.tolerance_pct = tolerance_pct
        self.quarantine_threshold = quarantine_threshold
        self.min_rows = min_rows

    def validate(
        self,
        ledger_path: Path,
        run_id: str,
        check_type: Literal["pnl", "bs", "cf"],
        section_map: Optional[dict[str, str]] = None,
        waivers: Optional[list[str]] = None,
    ) -> GuardianVerdict:
        # Guardian is a VALIDATOR — it accepts aggregate facts
        # (per-period checks can be added later as separate improvement)
        ledger_path = Path(ledger_path)
        # Pre-check: empty ledger → FAIL verdict (never call FactSheet on empty)
        import polars as _pl
        if ledger_path.exists():
            _df = _pl.read_parquet(ledger_path)
            if _df.height == 0:
                return GuardianVerdict(
                    verdict=CheckStatus.FAIL,
                    checks=[GuardianCheck(
                        name="coverage",
                        status=CheckStatus.FAIL,
                        detail="Empty ledger — 0 rows",
                    )],
                    facts=None,
                )

        try:
            facts = FactSheet.from_ledger(
                ledger_path=ledger_path,
                run_id=run_id,
                aggregate=True,   # explicit: Guardian validates aggregate view
                quarantine_path=Path(f"outputs/{run_id}/quarantine.parquet"),
                waivers=waivers,
            )
        except (ValueError, FileNotFoundError) as e:
            return GuardianVerdict(
                verdict=CheckStatus.FAIL,
                checks=[GuardianCheck(
                    name="factsheet",
                    status=CheckStatus.FAIL,
                    detail=f"Cannot build factsheet: {str(e)[:200]}",
                )],
                facts=None,
            )

        checks: list[GuardianCheck] = [
            self._check_coverage(facts),
            self._check_provenance(facts),
            self._check_quarantine(facts),
        ]

        if check_type == "bs":
            checks.append(self._check_ale(facts, section_map))
        elif check_type == "cf":
            checks.append(self._check_cf_math(facts))

        if any(c.status == CheckStatus.FAIL for c in checks):
            verdict = CheckStatus.FAIL
        elif any(c.status == CheckStatus.WARN for c in checks):
            verdict = CheckStatus.WARN
        else:
            verdict = CheckStatus.PASS

        return GuardianVerdict(verdict=verdict, checks=checks, facts=facts)

    # --- Individual checks ---

    def _check_coverage(self, facts: FactSheet) -> GuardianCheck:
        if facts.row_count == 0:
            return GuardianCheck(
                name="coverage", status=CheckStatus.FAIL,
                detail="Empty ledger",
            )
        if facts.row_count < self.min_rows:
            return GuardianCheck(
                name="coverage", status=CheckStatus.WARN,
                detail=f"Low row count: {facts.row_count}",
            )
        return GuardianCheck(
            name="coverage", status=CheckStatus.PASS,
            detail=f"{facts.row_count} rows",
        )

    def _check_provenance(self, facts: FactSheet) -> GuardianCheck:
        if facts.provenance not in ("synthetic", "real_anonymized"):
            return GuardianCheck(
                name="provenance", status=CheckStatus.FAIL,
                detail=f"Invalid: {facts.provenance}",
            )
        return GuardianCheck(
            name="provenance", status=CheckStatus.PASS,
            detail=facts.provenance,
        )

    def _check_quarantine(self, facts: FactSheet) -> GuardianCheck:
        total = facts.row_count + facts.quarantine_count
        if total == 0:
            return GuardianCheck(
                name="quarantine", status=CheckStatus.FAIL,
                detail="Zero rows total",
            )
        ratio = facts.quarantine_count / total
        if ratio >= self.quarantine_threshold:
            return GuardianCheck(
                name="quarantine", status=CheckStatus.FAIL,
                detail=f"{ratio:.1%} quarantined (>= {self.quarantine_threshold:.0%})",
                evidence={"quarantined": facts.quarantine_count, "total": total},
            )
        if ratio > 0:
            return GuardianCheck(
                name="quarantine", status=CheckStatus.WARN,
                detail=f"{ratio:.1%} quarantined",
            )
        return GuardianCheck(
            name="quarantine", status=CheckStatus.PASS,
            detail="0 quarantined",
        )

    def _check_ale(self, facts: FactSheet,
                   section_map: Optional[dict]) -> GuardianCheck:
        if not section_map:
            return GuardianCheck(
                name="A=L+E", status=CheckStatus.WARN,
                detail="section_map not provided — skipped",
            )

        a = l = e = 0
        unknown_codes = []
        for code, amt in facts.numbers.items():
            sec = section_map.get(code)
            if sec == "asset":
                a += amt
            elif sec == "liability":
                l += amt
            elif sec == "equity":
                e += amt
            else:
                unknown_codes.append(code)

        a, l, e = a / 100.0, l / 100.0, e / 100.0
        diff = abs(a - (l + e))
        pct = diff / max(abs(a), 1)

        if pct > self.tolerance_pct:
            return GuardianCheck(
                name="A=L+E", status=CheckStatus.FAIL,
                detail=f"A={a:,.0f}, L+E={l+e:,.0f}, diff={diff:,.0f} ({pct:.2%})",
                evidence={
                    "assets": a, "liabilities": l, "equity": e,
                    "diff": diff, "unknown_codes": unknown_codes[:5],
                },
            )
        return GuardianCheck(
            name="A=L+E", status=CheckStatus.PASS,
            detail=f"A={a:,.0f} = L+E={l+e:,.0f}",
        )

    def _check_cf_math(self, facts: FactSheet) -> GuardianCheck:
        op = facts.numbers.get("CF_OP", 0) / 100.0
        inv = facts.numbers.get("CF_INV", 0) / 100.0
        fin = facts.numbers.get("CF_FIN", 0) / 100.0
        net = facts.numbers.get("CF_NET", 0) / 100.0

        if op == 0 and net == 0:
            return GuardianCheck(
                name="CF Math", status=CheckStatus.WARN,
                detail="No CF data detected",
            )

        calc = op + inv + fin
        diff = abs(calc - net)
        pct = diff / max(abs(net), 1)

        if pct > self.tolerance_pct:
            return GuardianCheck(
                name="CF Math", status=CheckStatus.FAIL,
                detail=f"Op+Inv+Fin={calc:,.0f} != Net={net:,.0f}, diff={diff:,.0f}",
                evidence={"op": op, "inv": inv, "fin": fin, "net": net},
            )
        return GuardianCheck(
            name="CF Math", status=CheckStatus.PASS,
            detail=f"Op+Inv+Fin={calc:,.0f} = Net={net:,.0f}",
        )
