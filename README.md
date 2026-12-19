# Agentic Analytics Platform on a Data Warehouse

Ask business questions in plain English about NYC yellow-taxi trips. A batch pipeline (PySpark → dbt → DuckDB) builds a star-schema warehouse, Airflow schedules it daily, and a LangGraph agent turns each question into SQL, validates it, runs it read-only, fixes its own mistakes and explains the result.

```
 TLC parquet ──► PySpark ingest ──► staging parquet ──► dbt (DuckDB) ──► star schema
 (raw, ~3M rows/month)  clean, type,     (partitioned       staging views     fct_trips
                        dedupe            by month)         + marts + tests   dim_zone / dim_date
                                                                              dim_payment_type / dim_vendor
                                       Airflow DAG: download >> spark_ingest >> dbt_build >> agent_smoke_test

 question ──► LangGraph agent ──────────────────────────────────────────────► answer + SQL + rows
              generate_sql ─► validate ─► execute ─► explain
                    ▲            │           │
                    └── repair ◄─┴── error ──┘   (max 3 attempts, then give up)
```

## What's in here

| Path | What it does |
|---|---|
| `scripts/download_data.py` | Downloads real TLC Yellow Taxi monthly parquet + the zone lookup |
| `scripts/generate_sample_data.py` | Synthetic data with the identical schema (for CI / offline work), including dirty rows |
| `pipeline/spark_ingest.py` | PySpark: standardise column names/types across years, drop invalid trips (negative fares, zero distance, bad timestamps, out-of-range months), dedupe, hash a `trip_id`, write month-partitioned parquet |
| `warehouse/` | dbt-duckdb project: staging views → `fct_trips` + 4 dimensions, with documented columns and 15 data tests (unique, not-null, FK relationships, a custom fare check) |
| `dags/taxi_warehouse_dag.py` | Airflow DAG (2.x and 3.x) that runs the whole thing daily, with retries |
| `agent/graph.py` | The LangGraph state machine |
| `agent/guard.py` | SQL guardrails (sqlglot) and the locked-down DuckDB executor |
| `agent/schema.py` | Builds the schema prompt from the live warehouse + dbt column docs + sample category values |
| `benchmark/` | 30-question benchmark with gold SQL; reports execution accuracy, latency and cost |
| `tests/` | 35 pytest tests: guardrails, graph paths (with a fake LLM), scoring |

## Guardrails (why the agent can't hurt the warehouse)

Every generated query goes through `validate_sql()` before it runs:

- exactly **one statement**, and it must be a `SELECT` / set operation (CTEs allowed)
- no `INSERT/UPDATE/DELETE/DROP/CREATE/ALTER/COPY/ATTACH/PRAGMA/SET/INSTALL`, even nested
- no file/network/env functions (`read_csv`, `read_parquet`, `glob`, `getenv`, …)
- only whitelisted warehouse tables (staging and system schemas are hidden)
- **schema-aware**: sqlglot qualifies every column against the real schema, so hallucinated columns are caught before execution and the error goes back to the model
- a `LIMIT` is added if missing

Then `execute_readonly()` opens DuckDB with `read_only=True`, external access disabled and configuration locked, caps the rows returned and interrupts queries that run past a timeout.

## Self-correction

If validation or execution fails, the error text (e.g. *"Column 'tip_pct' could not be resolved"*) is sent back with the failed query and the model tries again, up to `AGENT_MAX_ATTEMPTS` (default 3). The benchmark counts how many questions were only answered correctly thanks to a repair.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt           # needs Java 17+ for PySpark

make data          # real TLC data, Jan-Mar 2024 (~9M rows)   or: make sample
make warehouse     # Spark ingest + dbt build (models + tests)

cp .env.example .env   # add ANTHROPIC_API_KEY (console.anthropic.com)
make ask               # interactive: question> Which 5 pickup zones had the most trips?
make benchmark
make test
```

No API key? Everything still runs: the agent falls back to a small rule-based model (`agent/offline.py`) so the pipeline, tests and CI work offline. It's a baseline, not the thing being measured.

## API key setup

The key lives only on your machine and in GitHub's encrypted secrets, never in the code.

**Local:**
```bash
cp .env.example .env          # .env is in .gitignore, so it is never committed
# open .env and paste:  ANTHROPIC_API_KEY=sk-ant-...
git check-ignore .env         # prints ".env" = safe
```
`agent/config.py` loads `.env` automatically. Check it's picked up with `python -m agent.cli "How many trips are there?"`: the offline warning should no longer appear.

**GitHub Actions:** repo **Settings → Secrets and variables → Actions → New repository secret**, name `ANTHROPIC_API_KEY`, paste the key. Then **Actions → claude-benchmark → Run workflow**. That workflow downloads real January 2024 data, builds the warehouse, runs the benchmark and uploads the results. It only runs when you start it, since each run costs API credits. The normal `ci` workflow needs no key (it uses the offline model).

If a key ever lands in a commit, revoke it in the Anthropic Console right away and create a new one; deleting the commit is not enough.

## Benchmark

`python -m benchmark.run_benchmark` runs 30 questions (6 easy, 11 medium, 11 hard, 2 that must be refused: an off-topic question and a "delete" request).

**Execution accuracy**: a prediction is correct when every gold result column appears in the prediction with the same values (rounded to 2 dp; order-sensitive only for top-N questions) and the row count matches. Column names and extra columns don't matter.

| Model | Execution accuracy | Easy | Medium | Hard | Refusals | Median latency | Cost / query |
|---|---|---|---|---|---|---|---|
| Offline rule-based baseline (synthetic data) | 60% | 83% | 91% | 9% | 100% | 0.02 s | $0 |
| `claude-opus-5-5` | _run `make benchmark`_ | | | | | | |

Per-question results (SQL, answer, attempts, tokens) are written to `benchmark/results/`.

## Example

```
question> What is the tip percentage for credit card trips by pickup borough?

SELECT z.borough, ROUND(100.0 * SUM(f.tip_amount) / SUM(f.fare_amount), 2) AS tip_pct
FROM fct_trips AS f
JOIN dim_zone AS z ON f.pickup_zone_id = z.zone_id
JOIN dim_payment_type AS p ON f.payment_type_id = p.payment_type_id
WHERE p.payment_type_name = 'Credit card'
GROUP BY z.borough

→ a 1-3 sentence plain-English answer, plus the rows
```

## Configuration

| Env var | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | – | unset → offline model |
| `ANTHROPIC_MODEL` | `claude-opus-5-5` | any Claude model id |
| `AGENT_OFFLINE` | – | `1` forces the offline model |
| `AGENT_MAX_ATTEMPTS` | 3 | generate + repairs |
| `AGENT_MAX_ROWS` | 200 | rows returned to the agent |
| `AGENT_QUERY_TIMEOUT_S` | 20 | per-query timeout |
| `AGENT_SCHEMA_CONTEXT` | `full` | `minimal` drops dbt column docs and category values from the prompt (for A/B evals) |
| `WAREHOUSE_PATH` | `data/warehouse.duckdb` | |

## Moving to BigQuery

The dbt models are plain SQL; swapping `dbt-duckdb` for `dbt-bigquery` needs a new profile and replacing `read_parquet(...)` in the two staging models with a source table. The agent's guard uses sqlglot, so set `DIALECT = "bigquery"` in `agent/guard.py` and point `execute_readonly` at a BigQuery client with a read-only service account.
