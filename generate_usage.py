"""
Creates data/sample_usage.csv: synthetic hourly smart-meter readings.

The format (timestamp, kWh per hour) mirrors the interval data a utility
shares through Green Button Connect My Data. No real customer data is used.

The data runs from August 1 to partway through November, with a cold-weather
spike in November, so the bill estimator has something realistic to flag.

Run:  python3 generate_usage.py
"""

import csv
import math
import random
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).parent / "data" / "sample_usage.csv"
START = datetime(2026, 8, 1)
END = datetime(2026, 11, 19)  # stop mid-month, like checking a bill "so far"

# Monthly multipliers: summer AC, mild fall, then a November heating spike.
MONTH_FACTOR = {8: 1.3, 9: 1.0, 10: 0.85, 11: 1.7}
BASE_KWH = 0.8  # average household draw per hour before adjustments


def hourly_kwh(ts, rng):
    hour = ts.hour
    # Two daily peaks: a small morning bump and a larger evening one.
    daily_shape = (
        1
        + 0.5 * math.exp(-((hour - 7) ** 2) / 4)
        + 0.9 * math.exp(-((hour - 19) ** 2) / 6)
    )
    weekend = 1.1 if ts.weekday() >= 5 else 1.0
    noise = rng.uniform(0.85, 1.15)
    return round(BASE_KWH * daily_shape * weekend * MONTH_FACTOR[ts.month] * noise, 3)


def main():
    rng = random.Random(42)  # fixed seed so results are reproducible
    OUT.parent.mkdir(exist_ok=True)
    ts, rows = START, 0
    with open(OUT, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "kwh"])
        while ts < END:
            writer.writerow([ts.isoformat(), hourly_kwh(ts, rng)])
            ts += timedelta(hours=1)
            rows += 1
    print(f"Wrote {rows} hourly readings to {OUT.relative_to(OUT.parent.parent)}")


if __name__ == "__main__":
    main()
