"""Generate synthetic trips with the exact TLC Yellow Taxi schema.

Useful for CI and offline development when the real data can't be downloaded.
The real data (scripts/download_data.py) is what the benchmark numbers should
be reported on.

Usage:
    python scripts/generate_sample_data.py --rows 200000
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"

NAMED_ZONES = [
    (132, "Queens", "JFK Airport", "Airports"),
    (138, "Queens", "LaGuardia Airport", "Airports"),
    (1, "EWR", "Newark Airport", "EWR"),
    (161, "Manhattan", "Midtown Center", "Yellow Zone"),
    (162, "Manhattan", "Midtown East", "Yellow Zone"),
    (230, "Manhattan", "Times Sq/Theatre District", "Yellow Zone"),
    (236, "Manhattan", "Upper East Side North", "Yellow Zone"),
    (237, "Manhattan", "Upper East Side South", "Yellow Zone"),
    (186, "Manhattan", "Penn Station/Madison Sq West", "Yellow Zone"),
    (48, "Manhattan", "Clinton East", "Yellow Zone"),
    (79, "Manhattan", "East Village", "Yellow Zone"),
    (68, "Manhattan", "East Chelsea", "Yellow Zone"),
    (142, "Manhattan", "Lincoln Square East", "Yellow Zone"),
    (170, "Manhattan", "Murray Hill", "Yellow Zone"),
    (234, "Manhattan", "Union Sq", "Yellow Zone"),
    (61, "Brooklyn", "Crown Heights North", "Boro Zone"),
    (181, "Brooklyn", "Park Slope", "Boro Zone"),
    (255, "Brooklyn", "Williamsburg (North Side)", "Boro Zone"),
    (7, "Queens", "Astoria", "Boro Zone"),
    (129, "Queens", "Jackson Heights", "Boro Zone"),
    (69, "Bronx", "East Concourse/Concourse Village", "Boro Zone"),
    (247, "Bronx", "West Concourse", "Boro Zone"),
    (206, "Staten Island", "Saint George/New Brighton", "Boro Zone"),
]
BOROUGHS = ["Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island"]


def zones() -> pd.DataFrame:
    named = {z[0]: z for z in NAMED_ZONES}
    rows = []
    rng = np.random.default_rng(7)
    for loc in range(1, 266):
        if loc in named:
            rows.append(named[loc])
        else:
            b = BOROUGHS[rng.integers(0, len(BOROUGHS))]
            rows.append((loc, b, f"{b} Zone {loc}", "Boro Zone"))
    rows.append((264, "Unknown", "N/A", "N/A"))
    rows.append((265, "N/A", "Outside of NYC", "N/A"))
    df = pd.DataFrame(rows, columns=["LocationID", "Borough", "Zone", "service_zone"])
    return df.drop_duplicates("LocationID", keep="last").sort_values("LocationID")


def trips(n: int, year: int, month: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    # Manhattan-heavy pickup distribution, like the real data
    hot = np.array([132, 138, 161, 162, 230, 236, 237, 186, 48, 79, 68, 142, 170, 234])
    pu = np.where(rng.random(n) < 0.7, rng.choice(hot, n), rng.integers(1, 264, n))
    do = np.where(rng.random(n) < 0.6, rng.choice(hot, n), rng.integers(1, 264, n))

    start = pd.Timestamp(year=year, month=month, day=1)
    days = pd.Period(start, "M").days_in_month
    secs = rng.integers(0, days * 86400, n)
    pickup = start + pd.to_timedelta(secs, unit="s")

    airport = np.isin(pu, [132, 138]) | np.isin(do, [132, 138])
    dist = np.round(np.where(airport, rng.gamma(9, 2.0, n), rng.gamma(1.8, 1.1, n)), 2)
    mins = np.clip(dist * rng.uniform(2.5, 5.5, n) + rng.normal(4, 2, n), 1, 180)
    dropoff = pickup + pd.to_timedelta(mins * 60, unit="s").round("s")

    fare = np.round(3.0 + dist * 2.5 + mins * 0.7, 2)
    payment = rng.choice([1, 2, 3, 4], n, p=[0.78, 0.18, 0.02, 0.02])
    tip = np.where(payment == 1, np.round(fare * rng.choice([0, 0.15, 0.2, 0.25, 0.3], n), 2), 0.0)
    tolls = np.where(airport & (rng.random(n) < 0.4), 6.94, 0.0)
    cong = np.where(rng.random(n) < 0.9, 2.5, 0.0)
    airport_fee = np.where(np.isin(pu, [132, 138]), 1.75, 0.0)
    extra = rng.choice([0.0, 1.0, 2.5], n)
    total = np.round(fare + extra + 0.5 + tip + tolls + 1.0 + cong + airport_fee, 2)

    df = pd.DataFrame({
        "VendorID": rng.choice([1, 2], n, p=[0.25, 0.75]).astype("int32"),
        "tpep_pickup_datetime": pickup,
        "tpep_dropoff_datetime": dropoff,
        "passenger_count": rng.choice([1, 1, 1, 1, 2, 2, 3, 4, 5, 6], n).astype("float64"),
        "trip_distance": dist,
        "RatecodeID": np.where(airport & (rng.random(n) < 0.5), 2, 1).astype("float64"),
        "store_and_fwd_flag": rng.choice(["N", "Y"], n, p=[0.995, 0.005]),
        "PULocationID": pu.astype("int32"),
        "DOLocationID": do.astype("int32"),
        "payment_type": payment.astype("int64"),
        "fare_amount": fare,
        "extra": extra,
        "mta_tax": 0.5,
        "tip_amount": tip,
        "tolls_amount": tolls,
        "improvement_surcharge": 1.0,
        "total_amount": total,
        "congestion_surcharge": cong,
        "Airport_fee": airport_fee,
    })
    # Inject the dirty rows the real data has, so the cleaning step has work to do
    bad = rng.random(n) < 0.01
    df.loc[bad, "trip_distance"] = 0.0
    neg = rng.random(n) < 0.003
    df.loc[neg, "fare_amount"] = -df.loc[neg, "fare_amount"]
    return df


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--rows", type=int, default=200_000, help="rows per month")
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--months", type=int, nargs="+", default=[1, 2, 3])
    args = p.parse_args()

    (RAW / "trips").mkdir(parents=True, exist_ok=True)
    zones().to_csv(RAW / "taxi_zone_lookup.csv", index=False)
    for m in args.months:
        out = RAW / "trips" / f"yellow_tripdata_{args.year}-{m:02d}.parquet"
        trips(args.rows, args.year, m, seed=m).to_parquet(out, index=False, coerce_timestamps="us", allow_truncated_timestamps=True)
        print(f"wrote {out} ({args.rows:,} rows)")


if __name__ == "__main__":
    main()
