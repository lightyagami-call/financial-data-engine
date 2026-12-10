"""Line-level GL validator for raw journal exports (answer-keyed finance-factory data).

Decision per line: accepted | repaired | quarantined. Entry-level semantics: an entry is posted whole or not at all.
Principles (each calibrated on CLEAN data first):
  * format dirt is repaired (padding, thousands comma, '$206.40' / '684,00' major-unit text -> minor, literal '\\x00\\x07' tails,
    Excel serial dates, separator-dependent dates learned from the column, FY-quarter months derived from posting_date);
  * a repair that could change the AMOUNT (sign, parentheses, major-unit text) is accepted only if its entry then balances;
  * null tokens, impossible dates, unknown accounts, unbalanced entries -> quarantine (never guessed);
  * duplicates are resolved on (canonical journal id, line no); identical copies drop the non-canonical one; near-duplicates are
    resolved by local/USD consistency or quarantined;
  * the local x FX == USD identity is NOT a hard rule (it holds on only ~96% of clean lines: realised FX differences).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from src.fde.core.periods import PeriodError
from src.fde.tables.core import RowResult, learn_conventions, parse_with_conventions

NULLS = {"", "n/a", "na", "null", "none", "tbd", "nan", "inf", "-inf", "+inf"}
_ESC = re.compile(r"(\\x[0-9a-fA-F]{2})+$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_CUR = re.compile(r"(?i)\b(usd|eur|gbp|inr)\b|[$€£₹]")
NEEDS_CORROBORATION = {"sign", "parentheses", "major-unit", "decimal-comma", "currency-token"}
AMOUNTS = ("local_amount_minor", "debit_usd_minor", "credit_usd_minor")


def cell_minor(raw):
    """-> (value|None, kinds:list). value None => unusable."""
    s = str(raw if raw is not None else "")
    kinds = []
    t = _ESC.sub("", s)
    if t != s:
        kinds.append("escape-tail")
    t2 = _CTRL.sub("", t)
    if t2 != t:
        kinds.append("control")
    t3 = t2.strip()
    if t3 != t2:
        kinds.append("padding")
    t = t3
    if t.lower() in NULLS:
        return None, ["null"]
    neg = False
    m = re.fullmatch(r"\((.*)\)", t)
    if m:
        neg, t = True, m.group(1).strip(); kinds.append("parentheses")
    if t.startswith("-"):
        neg, t = True, t[1:].strip(); kinds.append("sign")
    u = _CUR.sub("", t).strip()
    if u != t:
        kinds.append("currency-token"); t = u
    major = False
    if re.fullmatch(r"\d{1,3}(,\d{3})+", t):
        t = t.replace(",", ""); kinds.append("thousands")
    elif re.fullmatch(r"\d+,\d{2}", t):
        t = t.replace(",", "."); kinds.append("decimal-comma"); major = True
    if re.fullmatch(r"\d+\.\d{1,2}", t):
        kinds.append("major-unit"); v = int((Decimal(t) * 100).to_integral_value())
    elif re.fullmatch(r"\d+", t):
        v = int(t)
    else:
        return None, ["unparseable"]
    return (-v if neg else v), kinds


def _date(raw, conv):
    t = str(raw or "").strip()
    if re.fullmatch(r"\d{5}", t) and 30000 <= int(t) <= 60000:
        return date(1899, 12, 30) + timedelta(days=int(t)), "excel-serial"
    d = parse_with_conventions(t, conv)
    return d, (None if t == d.isoformat() else "reformat")


def canon_jid(s: str) -> str:
    return s.strip().upper().removesuffix("-DUP")


def validate_gl(rows: list[dict], fx: Optional[dict] = None) -> list[RowResult]:
    conv = learn_conventions([r["posting_date"] for r in rows])
    name_of, type_of = {}, {}
    votes_n, votes_t = defaultdict(Counter), defaultdict(Counter)
    for r in rows:
        votes_n[r["account_code"]][r["account_name"]] += 1; votes_t[r["account_code"]][r["account_type"]] += 1
    for code in votes_n:
        n, c = votes_n[code].most_common(1)[0]
        if c / sum(votes_n[code].values()) >= 0.9:
            name_of[code] = n; type_of[code] = votes_t[code].most_common(1)[0][0]
    res = [RowResult(i, raw) for i, raw in enumerate(rows)]
    parsed = {}
    for r in res:                                                           # ---- row-level parse ----
        raw = r.raw
        jid = canon_jid(raw["journal_id"])
        r.out["journal_id"] = jid
        try:
            line_no = int(str(raw["line_no"]).strip())
        except ValueError:
            r.q("unparseable_line_no"); continue
        r.out["line_no"] = line_no
        ok = True
        try:
            d, kind = _date(raw["posting_date"], conv)
            r.out["posting_date"] = d.isoformat()
            if kind:
                r.repair("posting_date", raw["posting_date"], d.isoformat(), kind, "mixed_date_formats" if kind == "reformat" else "excel_serial_dates")
        except PeriodError:
            r.q("impossible_dates"); ok = False; d = None
        mraw = raw["month"].strip()
        if d is not None:
            calc = d.isoformat()[:7]
            if mraw == calc:
                r.out["month"] = calc
            else:
                mm = re.fullmatch(r"FY(\d{2})-Q([1-4])", mraw)
                if mm and 2000 + int(mm[1]) == d.year and (d.month - 1) // 3 + 1 == int(mm[2]):
                    r.repair("month", mraw, calc, "fiscal-quarter from posting_date", "fiscal_period_strings")
                else:
                    r.q("month_date_conflict")
        code = raw["account_code"].strip()
        if code not in name_of:
            r.q("unknown_account")
        else:
            r.out["account_code"] = code
            if raw["account_name"] != name_of[code]:
                r.repair("account_name", raw["account_name"], name_of[code], "by account_code", "gl_name_variant_wrong")
            if raw["account_type"] != type_of[code]:
                r.repair("account_type", raw["account_type"], type_of[code], "by account_code", "gl_name_variant_wrong")
        need = False
        for f in AMOUNTS:
            v, kinds = cell_minor(raw[f])
            if v is None:
                r.q("null_na_tbd_nan_inf" if kinds == ["null"] else "unparseable_amount"); ok = False; continue
            neg = "sign" in kinds or "parentheses" in kinds
            if neg:
                v = abs(v)
            if kinds:
                r.repair(f, raw[f], v, "+".join(kinds), "amount_format")
                need |= bool(NEEDS_CORROBORATION & set(kinds))
            r.out[f] = v
        r.out["_need_corr"] = need
        if ok and r.quarantine is None:
            dv, cv = r.out["debit_usd_minor"], r.out["credit_usd_minor"]
            if dv and cv:
                r.q("both_debit_and_credit")
        parsed[r.idx] = r
    # ---- duplicates: (canonical journal id, line no) ----
    groups = defaultdict(list)
    for r in res:
        if "line_no" in r.out:
            groups[(r.out["journal_id"], r.out["line_no"])].append(r)
    dropped = set()
    for key, g in groups.items():
        if len(g) == 1:
            continue
        fp = lambda x: tuple(x.out.get(k) for k in ("posting_date", "account_code") + AMOUNTS)
        if len({fp(x) for x in g}) == 1:
            keep = next((x for x in g if x.raw["journal_id"] == key[0]), g[0])
        else:                                                              # near-duplicate: resolve by local/USD consistency
            def consistent(x):
                try:
                    usd = x.out["debit_usd_minor"] + x.out["credit_usd_minor"]; loc = x.out["local_amount_minor"]
                    if x.raw["currency"] == "USD":
                        return loc == usd
                    return fx is not None and abs(loc * float(fx[(x.out.get("month"), x.raw["currency"])]) - usd) <= 1
                except Exception:
                    return False
            ok = [x for x in g if consistent(x)]
            keep = ok[0] if len(ok) == 1 else None
        for x in g:
            if x is not keep:
                x.q("duplicate_row"); dropped.add(x.idx)
        if keep is None:
            for x in g:
                x.q("near_duplicate_conflict")
    # ---- entry-level posting ----
    entries = defaultdict(list)
    for r in res:
        if "line_no" in r.out and r.idx not in dropped:
            entries[r.out["journal_id"]].append(r)
    for jid, lines in entries.items():
        if any(x.quarantine for x in lines):
            for x in lines:
                if not x.quarantine:
                    x.q("entry_has_quarantined_line")
            continue
        dr = sum(x.out["debit_usd_minor"] for x in lines); cr = sum(x.out["credit_usd_minor"] for x in lines)
        if dr != cr:
            for x in lines:
                x.q("unbalanced_entry")
    return [r.finish() for r in res]
