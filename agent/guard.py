"""SQL guardrails: read-only, schema-aware validation and safe execution.

Every query the LLM writes passes through validate_sql() before it touches the
warehouse, and execute_readonly() runs it on a read-only connection with
external file access disabled, a row cap and a timeout. Validation errors are
returned as plain text so the agent can feed them back to the model and let
it fix its own query.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify

DIALECT = "duckdb"

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create, exp.Alter,
    exp.Command, exp.Copy, exp.Pragma, exp.Set, exp.Use, exp.Attach, exp.Detach,
    exp.Transaction, exp.Commit, exp.Rollback, exp.Grant, exp.TruncateTable, exp.Install,
)
# Table functions / scalar functions that read files, hit the network or leak config
FORBIDDEN_FUNCTIONS = {
    "read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto", "read_text",
    "read_blob", "parquet_scan", "csv_scan", "glob", "duckdb_settings", "duckdb_secrets",
    "getenv", "current_setting", "load", "install", "httpfs", "sniff_csv", "query", "query_table",
}


class GuardError(ValueError):
    """Raised when a query is rejected. The message is shown to the LLM to self-correct."""


@dataclass
class ValidatedSQL:
    sql: str
    tables: set[str]
    limited: bool


def _forbidden_ast_types() -> tuple[type, ...]:
    # Some node classes don't exist in every sqlglot version
    return tuple(t for t in FORBIDDEN_NODES if isinstance(t, type))


def validate_sql(sql: str, allowed_tables: set[str], schema: dict | None = None,
                 max_rows: int = 200) -> ValidatedSQL:
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise GuardError("Empty query.")
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except ParseError as e:
        raise GuardError(f"SQL syntax error: {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise GuardError("Exactly one SQL statement is allowed.")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise GuardError(f"Only read-only SELECT queries are allowed (got {tree.key.upper()}).")
    bad = tree.find(*_forbidden_ast_types())
    if bad is not None:
        raise GuardError(f"Forbidden operation in query: {bad.key.upper()}.")

    for fn in tree.find_all(exp.Func):
        name = (fn.sql_name() if not isinstance(fn, exp.Anonymous) else fn.name).lower()
        if name in FORBIDDEN_FUNCTIONS:
            raise GuardError(f"Function {name}() is not allowed; query the warehouse tables only.")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables}
    used = set()
    for table in tree.find_all(exp.Table):
        if not table.name:  # e.g. unnest()/function sources
            continue
        if table.db and table.db.lower() not in ("main",):
            raise GuardError(f"Schema '{table.db}' is not accessible. Use only: {', '.join(sorted(allowed))}.")
        name = table.name.lower()
        if name in cte_names:
            continue
        if name not in allowed:
            raise GuardError(f"Unknown table '{table.name}'. Available tables: {', '.join(sorted(allowed))}.")
        used.add(name)

    if schema:  # schema-aware: catch hallucinated columns before execution
        try:
            qualify(tree.copy(), schema=schema, dialect=DIALECT, validate_qualify_columns=True)
        except OptimizeError as e:
            raise GuardError(f"{e}. Check column names against the schema.") from e

    limited = False
    if isinstance(tree, exp.Select) and tree.args.get("limit") is None:
        tree = tree.limit(max_rows)
        limited = True
    return ValidatedSQL(sql=tree.sql(dialect=DIALECT, pretty=True), tables=used, limited=limited)


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    elapsed_s: float
    truncated: bool


def execute_readonly(sql: str, warehouse: Path, max_rows: int = 200, timeout_s: float = 20.0) -> QueryResult:
    # Config is set at connect time (not with SET) because DuckDB shares one
    # database instance between connections to the same file in a process.
    con = duckdb.connect(str(warehouse), read_only=True,
                         config={"enable_external_access": False, "lock_configuration": True})
    try:
        timer = threading.Timer(timeout_s, con.interrupt)
        timer.start()
        t0 = time.perf_counter()
        try:
            cur = con.execute(sql)
            rows = cur.fetchmany(max_rows + 1)
        except duckdb.InterruptException as e:
            raise GuardError(f"Query exceeded the {timeout_s:.0f}s time limit; simplify it.") from e
        finally:
            timer.cancel()
        cols = [d[0] for d in cur.description]
        return QueryResult(cols, rows[:max_rows], time.perf_counter() - t0, len(rows) > max_rows)
    finally:
        con.close()
