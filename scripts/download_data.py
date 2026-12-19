"""Download real NYC TLC Yellow Taxi trip data and the taxi zone lookup.

Usage:
    python scripts/download_data.py --year 2024 --months 1 2 3

Files land in data/raw/. Each month is ~3M rows (~50 MB parquet).
"""
from __future__ import annotations

import argparse
import urllib.request
from pathlib import Path

BASE = "https://d37ci6vzurychx.cloudfront.net"
RAW = Path(__file__).resolve().parents[1] / "data" / "raw"


def fetch(url: str, dest: Path) -> None:
    if dest.exists():
        print(f"skip (exists) {dest.name}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    tmp.rename(dest)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--months", type=int, nargs="+", default=[1, 2, 3])
    args = p.parse_args()

    fetch(f"{BASE}/misc/taxi_zone_lookup.csv", RAW / "taxi_zone_lookup.csv")
    for m in args.months:
        name = f"yellow_tripdata_{args.year}-{m:02d}.parquet"
        fetch(f"{BASE}/trip-data/{name}", RAW / "trips" / name)


if __name__ == "__main__":
    main()
