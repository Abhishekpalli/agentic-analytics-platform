from agent.graph import AnalyticsAgent
from agent.offline import question_to_sql
from benchmark.run_benchmark import results_match


def test_results_match_ignores_names_order_and_extra_columns():
    gold = [("Manhattan", 3), ("Queens", 1)]
    assert results_match(gold, [(1, "Queens", 0.5), (3, "Manhattan", 0.7)], ordered=False)


def test_results_match_respects_order_when_required():
    gold = [("a", 3), ("b", 1)]
    assert results_match(gold, [("a", 3), ("b", 1)], ordered=True)
    assert not results_match(gold, [("b", 1), ("a", 3)], ordered=True)


def test_results_match_rounds_floats_and_checks_row_count():
    assert results_match([(1.234,)], [(1.2301,)], ordered=False)
    assert not results_match([(1,)], [(1,), (2,)], ordered=False)


def test_offline_model_end_to_end(settings):
    agent = AnalyticsAgent(settings)
    s = agent.ask("How many trips by borough?")
    assert s["status"] == "ok"
    assert dict(s["rows"]) == {"Manhattan": 3, "Queens": 1}


def test_offline_top_n():
    sql = question_to_sql("Which 3 pickup zones had the most trips?")
    assert "limit 3" in sql and "desc" in sql


def test_offline_refuses_unknown_question():
    assert question_to_sql("What's the weather?").startswith("CANNOT_ANSWER")
