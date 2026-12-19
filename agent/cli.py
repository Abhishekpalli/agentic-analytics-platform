"""Ask the warehouse a question.

    python -m agent.cli "Which 5 pickup zones had the most trips?"
    python -m agent.cli            # interactive
"""
from __future__ import annotations

import sys

from agent.graph import AnalyticsAgent, _fmt_table


def show(agent: AnalyticsAgent, q: str) -> None:
    s = agent.ask(q)
    if s.get("sql"):
        print(f"\n-- SQL (attempts: {s.get('attempts')})\n{s['sql']}\n")
    if s.get("rows"):
        print(_fmt_table(s["columns"], s["rows"], limit=15), "\n")
    print(f"[{s.get('status')}] {s.get('answer')}")
    print(f"({s['latency_s']}s, model={agent.model_name})\n")


def main() -> None:
    agent = AnalyticsAgent()
    if agent.settings.offline:
        print("! No ANTHROPIC_API_KEY found: running the offline rule-based model.\n", file=sys.stderr)
    if len(sys.argv) > 1:
        show(agent, " ".join(sys.argv[1:]))
        return
    while True:
        try:
            q = input("question> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q:
            show(agent, q)


if __name__ == "__main__":
    main()
