PY ?= python
ROWS ?= 300000

.PHONY: install data sample ingest dbt warehouse ask benchmark test all

install:
	$(PY) -m pip install -r requirements.txt

data:            ## real NYC TLC data (Jan-Mar 2024, ~9M rows)
	$(PY) scripts/download_data.py --year 2024 --months 1 2 3

sample:          ## synthetic data with the same schema (offline / CI)
	$(PY) scripts/generate_sample_data.py --rows $(ROWS)

ingest:
	$(PY) pipeline/spark_ingest.py

dbt:
	cd warehouse && dbt build --profiles-dir .

warehouse: ingest dbt

ask:
	$(PY) -m agent.cli

benchmark:
	$(PY) -m benchmark.run_benchmark

test:
	$(PY) -m pytest -q

all: data warehouse benchmark
