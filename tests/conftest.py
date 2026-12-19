"""Shared fixtures: a tiny warehouse built directly in DuckDB (no Spark/dbt needed)."""
from __future__ import annotations

import duckdb
import pytest

from agent.config import Settings
from agent.schema import load_schema


@pytest.fixture(scope="session")
def warehouse(tmp_path_factory):
    path = tmp_path_factory.mktemp("wh") / "test.duckdb"
    con = duckdb.connect(str(path))
    con.execute("""
        create table dim_zone as select * from (values
            (1, 'Newark Airport', 'EWR', 'EWR', true),
            (132, 'JFK Airport', 'Queens', 'Airports', true),
            (161, 'Midtown Center', 'Manhattan', 'Yellow Zone', false),
            (61, 'Crown Heights North', 'Brooklyn', 'Boro Zone', false)
        ) t(zone_id, zone_name, borough, service_zone, is_airport);
        create table dim_payment_type as select * from (values (1, 'Credit card'), (2, 'Cash'))
            t(payment_type_id, payment_type_name);
        create table dim_vendor as select * from (values (1, 'Creative Mobile Technologies'), (2, 'Curb Mobility'))
            t(vendor_id, vendor_name);
        create table dim_date as select * from (values
            (20240106, date '2024-01-06', 2024, 1, 1, 'January', 6, 6, 'Saturday', true),
            (20240108, date '2024-01-08', 2024, 1, 1, 'January', 8, 1, 'Monday', false)
        ) t(date_id, full_date, year, quarter, month, month_name, day_of_month, day_of_week, day_name, is_weekend);
        create table fct_trips as select * from (values
            ('a', 20240106, 1, 1, 161, 132, 8, 1, 2.0, 10.0, 20.0, 4.0, 24.0),
            ('b', 20240106, 2, 2, 161, 61, 9, 2, 3.0, 15.0, 18.0, 0.0, 18.0),
            ('c', 20240108, 2, 1, 132, 161, 17, 1, 18.0, 40.0, 70.0, 14.0, 90.0),
            ('d', 20240108, 2, 1, 161, 161, 18, 1, 1.0, 6.0, 9.0, 2.0, 11.0)
        ) t(trip_id, pickup_date_id, vendor_id, payment_type_id, pickup_zone_id, dropoff_zone_id,
            pickup_hour, passenger_count, trip_distance_mi, trip_duration_min, fare_amount, tip_amount,
            total_amount);
    """)
    con.close()
    return path


@pytest.fixture(scope="session")
def schema(warehouse):
    return load_schema(warehouse)


@pytest.fixture
def settings(warehouse, monkeypatch):
    monkeypatch.setenv("AGENT_OFFLINE", "1")
    return Settings(warehouse_path=warehouse, manifest_path=warehouse.parent / "none.json")
