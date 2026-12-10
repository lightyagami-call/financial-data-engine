"""Pydantic COA model — L1 config governance."""
import json
from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


class CoaAccount(BaseModel):
    code: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    aliases: list[str] = Field(default_factory=list)
    statement: Literal["income", "balance", "cash_flow"] = "income"
    normal_balance: Literal["debit", "credit"]          # REQUIRED: a silent default hid wrong values
    account_class: Literal[
        "asset", "contra", "liability", "equity", "revenue", "expense", "subtotal", "other"
    ] = "other"
    parent_code: Optional[str] = None
    cash_flow_category: Optional[Literal["cash", "operating", "investing", "financing", "none"]] = None
    model_config = {"frozen": True}

    @model_validator(mode="after")
    def class_matches_normal_balance(self):
        want = {"asset": "debit", "expense": "debit",
                "liability": "credit", "equity": "credit", "revenue": "credit"}.get(self.account_class)
        if want and self.normal_balance != want:
            raise ValueError(
                f"{self.code} {self.name!r}: class '{self.account_class}' must have "
                f"normal_balance '{want}', got '{self.normal_balance}'"
            )
        return self


class CoaRule(BaseModel):
    pattern: str = Field(..., min_length=1)
    code: str = Field(..., min_length=1)
    model_config = {"frozen": True}


class CoaConfig(BaseModel):
    version: str = Field(..., min_length=1)
    source: str
    accounts: list[CoaAccount]
    rules: list[CoaRule] = Field(default_factory=list)
    model_config = {"frozen": True}

    @model_validator(mode="after")
    def integrity(self):
        codes = [a.code for a in self.accounts]
        if len(codes) != len(set(codes)):
            raise ValueError(f"Duplicate codes: {[c for c in codes if codes.count(c) > 1]}")
        code_set = set(codes)
        for r in self.rules:
            if r.code not in code_set:
                raise ValueError(f"Rule references unknown code: {r.code}")
        for a in self.accounts:
            alias_lc = [x.lower() for x in a.aliases]
            if len(alias_lc) != len(set(alias_lc)):
                raise ValueError(f"Duplicate aliases in {a.code}")
        return self

    def to_entries(self):
        from src.fde.pipeline.mapper import COAEntry
        return [COAEntry(a.code, a.name, a.aliases, a.parent_code, a.statement,
                         account_class=a.account_class, normal_balance=a.normal_balance,
                         cash_flow_category=a.cash_flow_category)
                for a in self.accounts]

    def to_rules(self):
        return [(r.pattern, r.code) for r in self.rules]


def load_coa(path):
    return CoaConfig(**json.loads(Path(path).read_text()))
