"""PySpark ingestion: raw TLC parquet -> cleaned, typed, deduplicated staging parquet.

Reads every monthly file in data/raw/trips, standardises column names and types,
drops invalid rows (negative fares, zero-distance trips, impossible timestamps),
deduplicates, and writes month-partitioned parquet to data/staging/trips.
dbt then models the staging layer into the star schema.

Usage:
    python pipeline/spark_ingest.py [--raw data/raw] [--out data/staging]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

ROOT = Path(__file__).resolve().parents[1]

COLUMNS = {
    "VendorID": ("vendor_id", T.IntegerType()),
    "tpep_pickup_datetime": ("pickup_at", T.TimestampType()),
    "tpep_dropoff_datetime": ("dropoff_at", T.TimestampType()),
    "passenger_count": ("passenger_count", T.IntegerType()),
    "trip_distance": ("trip_distance_mi", T.DoubleType()),
    "RatecodeID": ("rate_code_id", T.IntegerType()),
    "store_and_fwd_flag": ("store_and_fwd_flag", T.StringType()),
    "PULocationID": ("pickup_location_id", T.IntegerType()),
    "DOLocationID": ("dropoff_location_id", T.IntegerType()),
    "payment_type": ("payment_type_id", T.IntegerType()),
    "fare_amount": ("fare_amount", T.DoubleType()),
    "extra": ("extra_amount", T.DoubleType()),
    "mta_tax": ("mta_tax", T.DoubleType()),
    "tip_amount": ("tip_amount", T.DoubleType()),
    "tolls_amount": ("tolls_amount", T.DoubleType()),
    "improvement_surcharge": ("improvement_surcharge", T.DoubleType()),
    "total_amount": ("total_amount", T.DoubleType()),
    "congestion_surcharge": ("congestion_surcharge", T.DoubleType()),
    "Airport_fee": ("airport_fee", T.DoubleType()),
}


def spark_session() -> SparkSession:
    return (
        SparkSession.builder.appName("taxi-ingest")
        .master("local[*]")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "8")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )


def standardise(df: DataFrame) -> DataFrame:
    # Real TLC files vary in column casing across years (airport_fee vs Airport_fee)
    lower = {c.lower(): c for c in df.columns}
    cols = []
    for src, (dst, typ) in COLUMNS.items():
        actual = lower.get(src.lower())
        col = F.col(actual).cast(typ) if actual else F.lit(None).cast(typ)
        cols.append(col.alias(dst))
    return df.select(*cols)


def clean(df: DataFrame) -> DataFrame:
    duration_min = (F.col("dropoff_at").cast("long") - F.col("pickup_at").cast("long")) / 60.0
    return (
        df.withColumn("trip_duration_min", F.round(duration_min, 2))
        .where(F.col("pickup_at").isNotNull() & F.col("dropoff_at").isNotNull())
        .where((F.col("trip_duration_min") > 0) & (F.col("trip_duration_min") <= 300))
        .where((F.col("trip_distance_mi") > 0) & (F.col("trip_distance_mi") < 200))
        .where((F.col("fare_amount") >= 0) & (F.col("total_amount") >= 0))
        .where(F.col("pickup_location_id").between(1, 265) & F.col("dropoff_location_id").between(1, 265))
        .withColumn("pickup_month", F.date_format("pickup_at", "yyyy-MM"))
        .dropDuplicates(["vendor_id", "pickup_at", "dropoff_at", "pickup_location_id",
                         "dropoff_location_id", "total_amount"])
        .withColumn(
            "trip_id",
            F.sha2(F.concat_ws("|", "vendor_id", "pickup_at", "dropoff_at", "pickup_location_id",
                               "dropoff_location_id", "total_amount"), 256).substr(1, 16),
        )
    )


def run(raw: Path, out: Path) -> dict:
    spark = spark_session()
    spark.sparkContext.setLogLevel("WARN")
    trips_raw = spark.read.option("mergeSchema", "true").parquet(str(raw / "trips"))
    raw_count = trips_raw.count()

    # Real files contain stray timestamps from other months/years; keep only the
    # months named by the files we ingested (yellow_tripdata_YYYY-MM.parquet).
    months = sorted(f.stem.split("_")[-1] for f in (raw / "trips").glob("*.parquet"))
    trips = clean(standardise(trips_raw)).where(F.col("pickup_month").isin(months))
    trips.write.mode("overwrite").partitionBy("pickup_month").parquet(str(out / "trips"))

    zones = (
        spark.read.option("header", "true").csv(str(raw / "taxi_zone_lookup.csv"))
        .select(F.col("LocationID").cast("int").alias("location_id"),
                F.col("Borough").alias("borough"), F.col("Zone").alias("zone"),
                F.col("service_zone").alias("service_zone"))
    )
    zones.write.mode("overwrite").parquet(str(out / "zones"))

    clean_count = spark.read.parquet(str(out / "trips")).count()
    stats = {"raw_rows": raw_count, "clean_rows": clean_count,
             "dropped_rows": raw_count - clean_count}
    (out / "_ingest_stats.json").write_text(json.dumps(stats, indent=2))
    spark.stop()
    return stats


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--raw", type=Path, default=ROOT / "data" / "raw")
    p.add_argument("--out", type=Path, default=ROOT / "data" / "staging")
    args = p.parse_args()
    print(json.dumps(run(args.raw, args.out), indent=2))


if __name__ == "__main__":
    main()
