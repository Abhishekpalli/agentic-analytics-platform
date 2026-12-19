"""Run the text-to-SQL benchmark and report execution accuracy and latency.

    python -m benchmark.run_benchmark                 # all questions
    python -m benchmark.run_benchmark --ids q01 q09   # subset

Execution accuracy (EX): a prediction is correct when, for every column of
the gold result, the prediction has a column with the same values (rounded to
2 dp; compared as a multiset unless the case is `ordered`) and the same number
of rows. Extra columns in the prediction are allowed, column names and order
are ignored. Refusal cases are correct when the agent declines.

Writes benchmark/results/<model>_<timestamp>.json (per-case detail) and prints
a summary table.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import duckdb
import yaml

from agent.config import Settings
from agent.graph import AnalyticsAgent

HERE = Path(__file__).resolve().parent
# USD per million tokens (input, output); override via --price-in/--price-out
DEFAULT_PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}


def _norm(v):
    if isinstance(v, (float, Decimal)):
        return round(float(v), 2)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, bool):
        return int(v)
    return v


def results_match(gold_rows: list[tuple], pred_rows: list[tuple], ordered: bool) -> bool:
    if len(gold_rows) != len(pred_rows):
        return False
    if not gold_rows:
        return True
    gold_cols = [[_norm(r[i]) for r in gold_rows] for i in range(len(gold_rows[0]))]
    pred_cols = [[_norm(r[i]) for r in pred_rows] for i in range(len(pred_rows[0]))]
    key = (lambda c: c) if ordered else (lambda c: sorted(c, key=repr))
    pred_keys = [key(c) for c in pred_cols]
    used: set[int] = set()
    for gc in gold_cols:
        gk = key(gc)
        hit = next((j for j, pk in enumerate(pred_keys) if j not in used and pk == gk), None)
        if hit is None:
            return False
        used.add(hit)
    return True


def run(ids: list[str] | None, out_dir: Path, price_in: float | None, price_out: float | None) -> dict:
    settings = Settings()
    cases = yaml.safe_load((HERE / "questions.yaml").read_text())
    if ids:
        cases = [c for c in cases if c["id"] in ids]
    # Compute gold results first and close the connection, so the agent's own
    # locked-down connections open the database cleanly.
    with duckdb.connect(str(settings.warehouse_path), read_only=True) as con:
        gold_rows = {c["id"]: con.execute(c["gold"]).fetchall() for c in cases if c["gold"]}
    agent = AnalyticsAgent(settings)

    records = []
    errors_in_a_row = 0
    for c in cases:
        if errors_in_a_row >= 3:  # e.g. bad key or no credits: stop instead of failing every case
            raise SystemExit("Stopping: the first 3 questions all raised errors (see above).")
        t0 = time.perf_counter()
        try:
            s = agent.ask(c["question"])
        except Exception as e:  # count as a failure, keep going
            s = {"status": "error", "answer": repr(e), "latency_s": round(time.perf_counter() - t0, 3)}
        if c["gold"] is None:
            correct = s.get("status") in ("cannot_answer", "failed") and not s.get("rows")
        elif s.get("status") == "ok":
            correct = results_match(gold_rows[c["id"]], s.get("rows", []), c.get("ordered", False))
        else:
            correct = False
        usage = s.get("usage") or {}
        rec = {
            "id": c["id"], "difficulty": c["difficulty"], "question": c["question"],
            "correct": bool(correct), "status": s.get("status"), "attempts": s.get("attempts"),
            "self_corrected": bool(correct and (s.get("attempts") or 0) > 1),
            "latency_s": s.get("latency_s"), "sql": s.get("sql"), "answer": s.get("answer"),
            "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
        }
        records.append(rec)
        errors_in_a_row = errors_in_a_row + 1 if rec["status"] == "error" else 0
        print(f"{'PASS' if correct else 'FAIL'}  {c['id']}  {rec['latency_s']:>6}s  "
              f"attempts={rec['attempts']}  {c['question']}")
        if rec["status"] == "error":
            print(f"      error: {rec['answer'][:300]}")
    model = agent.model_name
    pin, pout = DEFAULT_PRICES.get(model, (0.0, 0.0))
    pin = price_in if price_in is not None else pin
    pout = price_out if price_out is not None else pout
    lat = sorted(r["latency_s"] for r in records if r["latency_s"] is not None)
    tok_in = sum(r["input_tokens"] for r in records)
    tok_out = sum(r["output_tokens"] for r in records)
    by_diff = {}
    for r in records:
        by_diff.setdefault(r["difficulty"], []).append(r["correct"])
    summary = {
        "model": model,
        "offline": settings.offline,
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "n": len(records),
        "execution_accuracy": round(sum(r["correct"] for r in records) / max(len(records), 1), 4),
        "accuracy_by_difficulty": {k: round(sum(v) / len(v), 4) for k, v in by_diff.items()},
        "self_corrected": sum(r["self_corrected"] for r in records),
        "latency_p50_s": round(statistics.median(lat), 3) if lat else None,
        "latency_p95_s": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 3) if lat else None,
        "input_tokens": tok_in, "output_tokens": tok_out,
        "cost_usd": round(tok_in / 1e6 * pin + tok_out / 1e6 * pout, 4),
        "cost_per_query_usd": round((tok_in / 1e6 * pin + tok_out / 1e6 * pout) / max(len(records), 1), 5),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{model}_{stamp}.json"
    path.write_text(json.dumps({"summary": summary, "cases": records}, indent=2, default=str))

    print("\n" + json.dumps(summary, indent=2))
    if settings.offline:
        print("\nNOTE: offline rule-based model. Set ANTHROPIC_API_KEY to benchmark Claude.")
    print(f"\nwrote {path}")
    return summary


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--ids", nargs="*")
    p.add_argument("--out", type=Path, default=HERE / "results")
    p.add_argument("--price-in", type=float, help="USD per 1M input tokens")
    p.add_argument("--price-out", type=float, help="USD per 1M output tokens")
    a = p.parse_args()
    run(a.ids, a.out, a.price_in, a.price_out)


if __name__ == "__main__":
    main()
