"""
Loads data/income_limits.csv into a SQLite database (energy_ally.db).

The eligibility tool queries this database with SQL instead of hard-coding
numbers, so updating the limits each year only means editing the CSV and
re-running this script.

Run:  python3 setup_db.py
"""

import csv
import sqlite3
from pathlib import Path

ROOT = Path(__file__).parent
DB_PATH = ROOT / "energy_ally.db"
INCOME_CSV = ROOT / "data" / "income_limits.csv"


def build_db():
    with open(INCOME_CSV, newline="") as f:
        rows = [
            (int(r["household_size"]), float(r["max_monthly_income"]))
            for r in csv.DictReader(f)
        ]

    conn = sqlite3.connect(DB_PATH)
    conn.execute("DROP TABLE IF EXISTS income_limits")
    conn.execute(
        """
        CREATE TABLE income_limits (
            household_size     INTEGER PRIMARY KEY,
            max_monthly_income REAL NOT NULL
        )
        """
    )
    conn.executemany("INSERT INTO income_limits VALUES (?, ?)", rows)
    conn.commit()
    conn.close()
    return len(rows)


if __name__ == "__main__":
    count = build_db()
    print(f"Loaded {count} income limits into {DB_PATH.name}")
