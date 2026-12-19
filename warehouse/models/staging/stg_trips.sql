-- Cleaned trips written by pipeline/spark_ingest.py (hive-partitioned by pickup_month)
select
    trip_id,
    vendor_id,
    pickup_at,
    dropoff_at,
    passenger_count,
    trip_distance_mi,
    trip_duration_min,
    rate_code_id,
    store_and_fwd_flag,
    pickup_location_id,
    dropoff_location_id,
    payment_type_id,
    fare_amount,
    extra_amount,
    mta_tax,
    tip_amount,
    tolls_amount,
    improvement_surcharge,
    congestion_surcharge,
    airport_fee,
    total_amount
from read_parquet('{{ var("staging_path") }}/trips/*/*.parquet', hive_partitioning = true)
