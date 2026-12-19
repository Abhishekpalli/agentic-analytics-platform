"""Build the schema context the LLM sees, from the live warehouse + dbt docs."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

# Low-cardinality text columns whose distinct values are worth showing the model,
# so it writes borough = 'Manhattan' rather than guessing 'MANHATTAN'.
SAMPLE_VALUE_COLUMNS = {
    ("dim_zone", "borough"),
    ("dim_zone", "service_zone"),
    ("dim_payment_type", "payment_type_name"),
    ("dim_vendor", "vendor_name"),
    ("dim_date", "day_name"),
    ("dim_date", "month_name"),
}


@dataclass
class Schema:
    tables: dict[str, list[tuple[str, str]]]  # table -> [(column, type)]
    descriptions: dict[str, str] = field(default_factory=dict)  # "table" or "table.col" -> text
    samples: dict[str, list[str]] = field(default_factory=dict)  # "table.col" -> values

    @property
    def allowed_tables(self) -> set[str]:
        return set(self.tables)

    def sqlglot_schema(self) -> dict[str, dict[str, str]]:
        return {t: {c: typ for c, typ in cols} for t, cols in self.tables.items()}

    def to_prompt(self) -> str:
        lines = []
        for table, cols in self.tables.items():
            desc = self.descriptions.get(table)
            lines.append(f"TABLE {table}" + (f"  -- {desc}" if desc else ""))
            for col, typ in cols:
                note = self.descriptions.get(f"{table}.{col}", "")
                vals = self.samples.get(f"{table}.{col}")
                if vals:
                    note = (note + " " if note else "") + "Values: " + ", ".join(repr(v) for v in vals)
                lines.append(f"  {col} {typ}" + (f"  -- {note}" if note else ""))
            lines.append("")
        lines.append("JOINS: fct_trips.pickup_zone_id / dropoff_zone_id -> dim_zone.zone_id; "
                     "fct_trips.pickup_date_id -> dim_date.date_id; "
                     "fct_trips.payment_type_id -> dim_payment_type.payment_type_id; "
                     "fct_trips.vendor_id -> dim_vendor.vendor_id")
        return "\n".join(lines)


def _dbt_descriptions(manifest: Path) -> dict[str, str]:
    if not manifest.exists():
        return {}
    data = json.loads(manifest.read_text())
    out: dict[str, str] = {}
    for node in data.get("nodes", {}).values():
        if node.get("resource_type") != "model":
            continue
        name = node["name"]
        if node.get("description"):
            out[name] = node["description"]
        for col, meta in node.get("columns", {}).items():
            if meta.get("description"):
                out[f"{name}.{col}"] = meta["description"]
    return out


def load_schema(warehouse: Path, manifest: Path | None = None, schema_name: str = "main") -> Schema:
    con = duckdb.connect(str(warehouse), read_only=True)
    try:
        rows = con.execute(
            "select table_name, column_name, data_type from information_schema.columns "
            "where table_schema = ? order by table_name, ordinal_position",
            [schema_name],
        ).fetchall()
        tables: dict[str, list[tuple[str, str]]] = {}
        for t, c, typ in rows:
            tables.setdefault(t, []).append((c, typ))
        samples = {}
        for t, c in SAMPLE_VALUE_COLUMNS:
            if t in tables:
                vals = con.execute(f'select distinct "{c}" from "{t}" where "{c}" is not null order by 1 limit 15').fetchall()
                samples[f"{t}.{c}"] = [str(v[0]) for v in vals]
    finally:
        con.close()
    return Schema(tables=tables, descriptions=_dbt_descriptions(manifest) if manifest else {}, samples=samples)
