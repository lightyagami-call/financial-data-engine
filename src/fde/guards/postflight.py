"""Post-flight checks — run AFTER pipeline. Warnings only."""


class PostflightWarning:
    def __init__(self, message: str):
        self.message = message

    def __repr__(self):
        return f"PostflightWarning({self.message})"


def postflight_check(
    input_amounts: list[float],
    ledger_amounts: list[int],       # in minor units (paise)
    quarantine_amounts: list[float],
    tolerance_pct: float = 0.01,
) -> list[PostflightWarning]:
    """
    Sum reconciliation: input sum vs (ledger/100 + quarantine) sum.
    Catches bug #6 (paise/dollar mismatch), silent amount corruption.
    """
    warnings: list[PostflightWarning] = []

    in_sum = sum(v for v in input_amounts if v is not None)
    ledger_sum = sum(ledger_amounts) / 100.0  # paise -> dollars
    quar_sum = sum(v for v in quarantine_amounts if v is not None)
    out_sum = ledger_sum + quar_sum

    diff = abs(in_sum - out_sum)
    denom = max(abs(in_sum), 1.0)
    pct = diff / denom

    if pct > tolerance_pct:
        warnings.append(PostflightWarning(
            f"SUM MISMATCH: input={in_sum:,.2f}, output={out_sum:,.2f}, "
            f"diff={diff:,.2f} ({pct:.2%}). "
            f"Possible: unit mismatch (paise vs dollars), silent corruption, sign flip."
        ))

    return warnings
