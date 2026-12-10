import hashlib, json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import polars as pl


@dataclass
class AnonymizationMap:
    entity_ids: dict[str, str] = field(default_factory=dict)
    customer_ids: dict[str, str] = field(default_factory=dict)
    amount_scale: float = 1.0
    entity_counter: int = 0
    customer_counter: int = 0

    def entity(self, name: str) -> str:
        key = str(name).strip()
        if key not in self.entity_ids:
            self.entity_counter += 1
            self.entity_ids[key] = f"ENT_{self.entity_counter:03d}"
        return self.entity_ids[key]

    def customer(self, name: str) -> str:
        key = str(name).strip()
        if key not in self.customer_ids:
            self.customer_counter += 1
            self.customer_ids[key] = f"CUST_{self.customer_counter:03d}"
        return self.customer_ids[key]

    def save_private(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "entity_ids": self.entity_ids,
            "customer_ids": self.customer_ids,
            "amount_scale": self.amount_scale,
        }, indent=2))


def anonymize_dataframe(df, amount_columns, entity_column=None,
                        customer_column=None, amap=None, amount_scale=1.0):
    amap = amap or AnonymizationMap(amount_scale=amount_scale)
    amap.amount_scale = amount_scale
    out = df
    for col in amount_columns:
        if col in out.columns:
            out = out.with_columns((pl.col(col) * amount_scale).alias(col))
    if entity_column and entity_column in out.columns:
        u = out[entity_column].unique().to_list()
        m = {x: amap.entity(x) for x in u if x is not None}
        out = out.with_columns(pl.col(entity_column).replace_strict(m, default=None).alias(entity_column))
    if customer_column and customer_column in out.columns:
        u = out[customer_column].unique().to_list()
        m = {x: amap.customer(x) for x in u if x is not None}
        out = out.with_columns(pl.col(customer_column).replace_strict(m, default=None).alias(customer_column))
    return out, amap


def input_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
