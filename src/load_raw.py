"""Load the support-ticket CSV into raw.tickets with pandas.

The table itself is created by sql/02_raw.sql. This script empties it
and loads the CSV, so it can be re-run without duplicating rows.
Every column is read as text, so the raw layer keeps the data as received.

The database connection is read from DATABASE_URL in the .env file,
so no password is stored in the code.

Usage (from the loop-project folder):
    python src/load_raw.py
"""

import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

PROJECT_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = PROJECT_DIR / "data" / "bizops_challenge_support_tickets.csv"
LOG_PATH = PROJECT_DIR / "output" / "load_raw_output.txt"

EXPECTED_ROWS = 100

load_dotenv(PROJECT_DIR / ".env")


def get_engine():
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        sys.exit("DATABASE_URL is not set. Add it to the .env file.")
    # SQLAlchemy needs the driver name; psycopg is version 3
    if db_url.startswith("postgresql://"):
        db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(db_url)


def main() -> int:
    lines = [f"load_raw log - {datetime.now():%Y-%m-%d %H:%M:%S}", ""]

    # Read every column as text; empty cells stay empty (become NULL)
    df = pd.read_csv(CSV_PATH, dtype=str)
    lines.append(f"Read {len(df)} rows from {CSV_PATH.name}")

    engine = get_engine()
    with engine.begin() as conn:
        # 1. Empty the table so re-runs don't duplicate rows
        conn.execute(text("TRUNCATE TABLE raw.tickets"))
        lines.append("Emptied raw.tickets")

        # 2. Append the rows into the existing table
        df.to_sql("tickets", conn, schema="raw", if_exists="append", index=False)
        lines.append("Loaded rows into raw.tickets")

        # 3. Verify
        row_count = conn.execute(text("SELECT COUNT(*) FROM raw.tickets")).scalar()
        lines.append(f"Row count: {row_count} (expected {EXPECTED_ROWS})")

        status_counts = conn.execute(
            text("SELECT status, COUNT(*) FROM raw.tickets GROUP BY status ORDER BY status")
        ).fetchall()
        lines.append("Rows by status:")
        for status, n in status_counts:
            lines.append(f"  {status}: {n}")

    ok = row_count == EXPECTED_ROWS
    lines.append("")
    lines.append("Result: OK" if ok else "Result: ROW COUNT MISMATCH")

    LOG_PATH.parent.mkdir(exist_ok=True)
    LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nLog saved to {LOG_PATH.relative_to(PROJECT_DIR)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())