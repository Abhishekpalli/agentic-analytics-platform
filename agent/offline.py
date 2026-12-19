"""OfflineModel: a rule-based stand-in for the LLM, used when no API key is set.

It understands a handful of question shapes (counts, averages and totals,
grouped by borough / zone / payment type / hour / weekday / month, top-N) so
the graph, the guardrails, the CLI and CI can be exercised end to end with no
network access. It is deliberately simple; it is not the thing being
benchmarked.
"""
from __future__ import annotations

import re

from langchain_core.messages import AIMessage, BaseMessage

METRICS = [
    (r"\b(tip|tips)\b.*\b(percent|percentage|rate|%)", "round(100.0 * sum(f.tip_amount) / nullif(sum(f.fare_amount), 0), 2)", "tip_pct"),
    (r"\baverage (fare|price)|avg fare|mean fare", "round(avg(f.fare_amount), 2)", "avg_fare"),
    (r"\baverage tip|avg tip", "round(avg(f.tip_amount), 2)", "avg_tip"),
    (r"\baverage (distance|trip distance|trip length)", "round(avg(f.trip_distance_mi), 2)", "avg_distance_mi"),
    (r"\baverage (duration|trip duration|time)", "round(avg(f.trip_duration_min), 2)", "avg_duration_min"),
    (r"\brevenue|total (amount|fares?|earnings)", "round(sum(f.total_amount), 2)", "total_revenue"),
    (r"\bpassengers\b", "sum(f.passenger_count)", "passengers"),
    (r"\b(how many|number of|count|busiest|most trips|most popular)\b", "count(*)", "trips"),
]
GROUPS = [
    (r"\bdropoff (zone|neighbou?rhood)s?\b|\bdrop[- ]?off zone", "dz.zone_name", "dropoff_zone",
     "join dim_zone dz on f.dropoff_zone_id = dz.zone_id"),
    (r"\b(pickup )?(zone|neighbou?rhood)s?\b", "pz.zone_name", "pickup_zone",
     "join dim_zone pz on f.pickup_zone_id = pz.zone_id"),
    (r"\bboroughs?\b", "pz.borough", "borough", "join dim_zone pz on f.pickup_zone_id = pz.zone_id"),
    (r"\bpayment (type|method)s?\b", "p.payment_type_name", "payment_type",
     "join dim_payment_type p on f.payment_type_id = p.payment_type_id"),
    (r"\bvendors?\b", "v.vendor_name", "vendor", "join dim_vendor v on f.vendor_id = v.vendor_id"),
    (r"\bhour", "f.pickup_hour", "pickup_hour", ""),
    (r"\b(day of (the )?week|weekday|days of the week)\b", "d.day_name", "day_name",
     "join dim_date d on f.pickup_date_id = d.date_id"),
    (r"\bmonth", "d.month_name", "month", "join dim_date d on f.pickup_date_id = d.date_id"),
]
BOROUGHS = ["Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island"]


def question_to_sql(q: str) -> str:
    ql = q.lower()
    metric = next(((e, a) for p, e, a in METRICS if re.search(p, ql)), None)
    if metric is None:
        return "CANNOT_ANSWER: offline mode only understands counts, averages, totals and tip rates"
    expr, alias = metric
    joins, where = [], []
    group = next(((e, a, j) for p, e, a, j in GROUPS if re.search(p, ql)), None)

    for b in BOROUGHS:
        if re.search(rf"\b(in|from) {b.lower()}\b", ql):
            joins.append("join dim_zone pz on f.pickup_zone_id = pz.zone_id")
            where.append(f"pz.borough = '{b}'")
    if "airport" in ql and not group:
        joins.append("join dim_zone pz on f.pickup_zone_id = pz.zone_id")
        where.append("pz.is_airport")
    if "weekend" in ql:
        joins.append("join dim_date d on f.pickup_date_id = d.date_id")
        where.append("d.is_weekend")
    if re.search(r"credit card", ql) and not (group and group[1] == "payment_type"):
        joins.append("join dim_payment_type p on f.payment_type_id = p.payment_type_id")
        where.append("p.payment_type_name = 'Credit card'")

    select = [f"{expr} as {alias}"]
    tail = ""
    if group:
        g_expr, g_alias, g_join = group
        if g_join:
            joins.append(g_join)
        select.insert(0, f"{g_expr} as {g_alias}")
        tail = f"\ngroup by {g_expr}"
        m = re.search(r"\b(\d{1,2})\b(?! ?(am|pm|%))", ql)
        n = int(m.group(1)) if m else 1
        if re.search(r"\b(busiest|most|highest|top)\b", ql):
            tail += f"\norder by {alias} desc\nlimit {n}"
        elif re.search(r"\b(lowest|least|fewest)\b", ql):
            tail += f"\norder by {alias} asc\nlimit {n}"
        else:
            tail += f"\norder by {g_alias}"

    seen, uniq = set(), []
    for j in joins:  # dedupe joins, keep order
        if j not in seen:
            seen.add(j)
            uniq.append(j)
    sql = "select " + ", ".join(select) + "\nfrom fct_trips f"
    if uniq:
        sql += "\n" + "\n".join(uniq)
    if where:
        sql += "\nwhere " + " and ".join(where)
    return sql + tail


class OfflineModel:
    """Duck-types the .invoke(messages) interface of a LangChain chat model."""

    name = "offline-rules"

    def invoke(self, messages: list[BaseMessage]) -> AIMessage:
        system = messages[0].content if messages else ""
        last = messages[-1].content
        if "explain query results" in system:
            return AIMessage(content=_explain(last))
        if "previous query failed" in last:
            return AIMessage(content="CANNOT_ANSWER: offline mode cannot repair queries")
        question = last.split("Question:", 1)[-1].strip()
        sql = question_to_sql(question)
        return AIMessage(content=sql if sql.startswith("CANNOT_ANSWER") else f"```sql\n{sql}\n```")


def _explain(prompt: str) -> str:
    table = prompt.split("):", 1)[-1].strip().splitlines()
    if len(table) < 2:
        return "The query returned no rows."
    header, first = table[0], table[1]
    return f"Top result ({header.strip()}): {first.strip()}. {len(table) - 1} row(s) returned."
