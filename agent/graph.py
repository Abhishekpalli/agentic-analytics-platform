"""The LangGraph agent: question -> SQL -> validate -> execute -> explain.

    START -> generate_sql -> validate --ok--> execute --ok--> explain -> END
                  ^             |               |
                  |          error            error
                  +--- repair <-+---------------+      (up to max_attempts)
                         |
                   too many attempts / CANNOT_ANSWER -> give_up -> END
"""
from __future__ import annotations

import re
import time
from typing import Any, Literal, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from agent import prompts
from agent.config import Settings, get_llm
from agent.guard import GuardError, execute_readonly, validate_sql
from agent.schema import Schema, load_schema


class AgentState(TypedDict, total=False):
    question: str
    sql: str
    error: str | None
    attempts: int
    columns: list[str]
    rows: list[tuple]
    truncated: bool
    answer: str
    status: Literal["ok", "cannot_answer", "failed"]
    messages: list[Any]
    trace: list[dict]
    usage: dict[str, int]


_SQL_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)


def extract_sql(text: str) -> str:
    m = _SQL_BLOCK.search(text)
    return (m.group(1) if m else text).strip()


def _add_usage(state: AgentState, msg: AIMessage) -> dict[str, int]:
    usage = dict(state.get("usage") or {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0})
    meta = getattr(msg, "usage_metadata", None) or {}
    usage["input_tokens"] += meta.get("input_tokens", 0)
    usage["output_tokens"] += meta.get("output_tokens", 0)
    usage["llm_calls"] += 1
    return usage


def _text(msg) -> str:
    """Plain text of a model reply (skips thinking blocks)."""
    t = getattr(msg, "text", None)
    return str(t) if isinstance(t, str) else str(msg.content)


def _fmt_table(columns: list[str], rows: list[tuple], limit: int = 25) -> str:
    out = [" | ".join(columns)]
    for r in rows[:limit]:
        out.append(" | ".join("" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v)) for v in r))
    return "\n".join(out)


def build_graph(schema: Schema, llm=None, settings: Settings | None = None):
    settings = settings or Settings()
    llm = llm or get_llm(settings)
    system = prompts.SQL_SYSTEM.format(schema=schema.to_prompt())
    sg_schema = schema.sqlglot_schema()

    def _trace(state: AgentState, step: str, **kw) -> list[dict]:
        return [*state.get("trace", []), {"step": step, "t": time.perf_counter(), **kw}]

    def generate_sql(state: AgentState) -> AgentState:
        messages = [SystemMessage(system), HumanMessage(prompts.SQL_USER.format(question=state["question"]))]
        msg = llm.invoke(messages)
        return _after_llm(state, messages, msg, "generate_sql")

    def repair(state: AgentState) -> AgentState:
        messages = [*state["messages"],
                    HumanMessage(prompts.REPAIR_USER.format(sql=state.get("sql", ""), error=state["error"]))]
        msg = llm.invoke(messages)
        return _after_llm(state, messages, msg, "repair")

    def _after_llm(state: AgentState, messages, msg: AIMessage, step: str) -> AgentState:
        text = _text(msg)
        update: AgentState = {
            "messages": [*messages, AIMessage(text)],
            "attempts": state.get("attempts", 0) + 1,
            "usage": _add_usage(state, msg),
        }
        if text.strip().startswith("CANNOT_ANSWER"):
            update.update(status="cannot_answer", error=None,
                          answer=text.split(":", 1)[-1].strip() or "This question can't be answered from the data.")
        else:
            update.update(sql=extract_sql(text), error=None)
        update["trace"] = _trace(state, step, sql=update.get("sql"))
        return update

    def validate(state: AgentState) -> AgentState:
        try:
            v = validate_sql(state["sql"], schema.allowed_tables, sg_schema, settings.max_rows)
            return {"sql": v.sql, "error": None, "trace": _trace(state, "validate", ok=True)}
        except GuardError as e:
            return {"error": f"Validation failed: {e}", "trace": _trace(state, "validate", ok=False, error=str(e))}

    def execute(state: AgentState) -> AgentState:
        try:
            r = execute_readonly(state["sql"], settings.warehouse_path, settings.max_rows, settings.query_timeout_s)
        except (GuardError, Exception) as e:  # duckdb errors are fed back to the model
            msg = str(e).splitlines()[0]
            return {"error": f"Execution failed: {msg}", "trace": _trace(state, "execute", ok=False, error=msg)}
        return {"columns": r.columns, "rows": r.rows, "truncated": r.truncated, "error": None,
                "trace": _trace(state, "execute", ok=True, rows=len(r.rows), db_s=round(r.elapsed_s, 4))}

    def explain(state: AgentState) -> AgentState:
        msg = llm.invoke([
            SystemMessage(prompts.EXPLAIN_SYSTEM),
            HumanMessage(prompts.EXPLAIN_USER.format(
                question=state["question"], n_rows=len(state["rows"]),
                truncated=", truncated" if state.get("truncated") else "",
                table=_fmt_table(state["columns"], state["rows"]))),
        ])
        text = _text(msg)
        return {"answer": text.strip(), "status": "ok", "usage": _add_usage(state, msg),
                "trace": _trace(state, "explain")}

    def give_up(state: AgentState) -> AgentState:
        return {"status": "failed",
                "answer": f"I couldn't produce a working query after {state.get('attempts', 0)} attempts. "
                          f"Last error: {state.get('error')}",
                "trace": _trace(state, "give_up")}

    def after_llm(state: AgentState) -> str:
        return END if state.get("status") == "cannot_answer" else "validate"

    def after_check(state: AgentState) -> str:
        if not state.get("error"):
            return "ok"
        return "repair" if state.get("attempts", 0) < settings.max_attempts else "give_up"

    g = StateGraph(AgentState)
    for name, fn in [("generate_sql", generate_sql), ("repair", repair), ("validate", validate),
                     ("execute", execute), ("explain", explain), ("give_up", give_up)]:
        g.add_node(name, fn)
    g.add_edge(START, "generate_sql")
    g.add_conditional_edges("generate_sql", after_llm, ["validate", END])
    g.add_conditional_edges("repair", after_llm, ["validate", END])
    g.add_conditional_edges("validate", after_check, {"ok": "execute", "repair": "repair", "give_up": "give_up"})
    g.add_conditional_edges("execute", after_check, {"ok": "explain", "repair": "repair", "give_up": "give_up"})
    g.add_edge("explain", END)
    g.add_edge("give_up", END)
    return g.compile()


class AnalyticsAgent:
    """Convenience wrapper: loads the schema once, then answers questions."""

    def __init__(self, settings: Settings | None = None, llm=None):
        self.settings = settings or Settings()
        self.schema = load_schema(self.settings.warehouse_path, self.settings.manifest_path)
        if self.settings.schema_context == "minimal":
            self.schema.descriptions, self.schema.samples = {}, {}
        self.llm = llm or get_llm(self.settings)
        self.graph = build_graph(self.schema, self.llm, self.settings)

    @property
    def model_name(self) -> str:
        return getattr(self.llm, "model", None) or getattr(self.llm, "name", type(self.llm).__name__)

    def ask(self, question: str) -> AgentState:
        t0 = time.perf_counter()
        state = self.graph.invoke({"question": question, "attempts": 0, "trace": []})
        state["latency_s"] = round(time.perf_counter() - t0, 3)
        state.pop("messages", None)
        return state
