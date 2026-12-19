"""Daily Airflow DAG: download -> Spark ingest -> dbt build (models + tests) -> agent smoke test.

Point AIRFLOW_HOME's dags_folder at this directory (or symlink this file) and set
PROJECT_DIR to the repo root. Works on Airflow 2.x and 3.x.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow import DAG

try:  # Airflow 3
    from airflow.providers.standard.operators.bash import BashOperator
except ImportError:  # Airflow 2
    from airflow.operators.bash import BashOperator

PROJECT_DIR = os.environ.get("PROJECT_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = os.environ.get("PROJECT_PYTHON", "python")

default_args = {
    "owner": "data-eng",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}

with DAG(
    dag_id="taxi_warehouse_daily",
    description="NYC taxi: raw parquet -> Spark staging -> dbt star schema -> agent smoke test",
    start_date=datetime(2024, 1, 1),
    schedule="@daily",
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["taxi", "warehouse", "llm"],
) as dag:
    # TLC publishes monthly files; the download step is idempotent and skips files it already has.
    download = BashOperator(
        task_id="download_raw",
        bash_command=f"cd {PROJECT_DIR} && {PY} scripts/download_data.py --year {{{{ macros.ds_format(ds, '%Y-%m-%d', '%Y') }}}} --months 1 2 3",
    )
    spark_ingest = BashOperator(
        task_id="spark_ingest",
        bash_command=f"cd {PROJECT_DIR} && {PY} pipeline/spark_ingest.py",
    )
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=f"cd {PROJECT_DIR}/warehouse && dbt build --profiles-dir .",
    )
    agent_smoke = BashOperator(
        task_id="agent_smoke_test",
        bash_command=f"cd {PROJECT_DIR} && {PY} -m benchmark.run_benchmark --ids q01 q07 q09",
    )

    download >> spark_ingest >> dbt_build >> agent_smoke
