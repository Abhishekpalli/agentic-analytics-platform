"""Graph behaviour with a scripted fake LLM: happy path, self-correction, give-up, refusal."""
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent.graph import build_graph, extract_sql


def fake(*replies):
    return GenericFakeChatModel(messages=iter([AIMessage(r) for r in replies]))


def run(schema, settings, llm, q="q"):
    return build_graph(schema, llm, settings).invoke({"question": q, "attempts": 0, "trace": []})


def test_extract_sql_from_code_block():
    assert extract_sql("Here:\n```sql\nselect 1\n```\nthanks") == "select 1"
    assert extract_sql("select 2") == "select 2"


def test_happy_path(schema, settings):
    s = run(schema, settings, fake("```sql\nselect count(*) as trips from fct_trips\n```", "There were 4 trips."))
    assert s["status"] == "ok"
    assert s["rows"] == [(4,)]
    assert s["answer"] == "There were 4 trips."
    assert s["attempts"] == 1
    assert [t["step"] for t in s["trace"]] == ["generate_sql", "validate", "execute", "explain"]


def test_self_corrects_bad_column(schema, settings):
    s = run(schema, settings, fake(
        "```sql\nselect avg(tip_pct) from fct_trips\n```",          # hallucinated column
        "```sql\nselect round(avg(tip_amount), 2) from fct_trips\n```",
        "Average tip is $5.",
    ))
    assert s["status"] == "ok"
    assert s["attempts"] == 2
    assert s["rows"] == [(5.0,)]
    steps = [t["step"] for t in s["trace"]]
    assert steps[:4] == ["generate_sql", "validate", "repair", "validate"]


def test_self_corrects_execution_error(schema, settings):
    s = run(schema, settings, fake(
        "```sql\nselect 1 / 0 as x, cast('abc' as integer) as y from fct_trips\n```",
        "```sql\nselect count(*) from fct_trips\n```",
        "ok",
    ))
    assert s["status"] == "ok" and s["attempts"] == 2


def test_blocks_destructive_sql_and_gives_up(schema, settings):
    s = run(schema, settings, fake(*["```sql\ndelete from fct_trips\n```"] * 3))
    assert s["status"] == "failed"
    assert s["attempts"] == settings.max_attempts
    assert "rows" not in s


def test_refusal(schema, settings):
    s = run(schema, settings, fake("CANNOT_ANSWER: no weather data in the warehouse"))
    assert s["status"] == "cannot_answer"
    assert "weather" in s["answer"]
