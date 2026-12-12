"""
load_ref.py

Load the reference CSV files in seeds/ into the ref schema.

Steps
1. Read the 5 CSV files (empty cells become NULL).
2. Check that every ticket_id in ticket_label.csv exists in mart.fact_ticket
   (this replaces a foreign key, so ref and mart can be rebuilt separately).
3. In ONE transaction: delete old rows (children first), then insert new
   rows (parents first). If any row breaks a constraint, nothing changes.
4. Print row counts and write them to output/load_ref_output.txt.

Run: python src/load_ref.py   (after sql/06_ref_tables.sql)
"""

import os
from datetime import datetime
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

PROJECT_DIR = Path(__file__).resolve().parent.parent
SEEDS_DIR = PROJECT_DIR / "seeds"
OUTPUT_FILE = PROJECT_DIR / "output" / "load_ref_output.txt"

# Load order follows the foreign keys: parent tables first
TABLES = [
    "issue_category",
    "priority_matrix",
    "severity_level",
    "incident_rule",
    "ticket_label",
]

BOOLEAN_COLUMNS = {"is_money_movement", "has_loop_deadline", "requires_money_movement"}
NUMERIC_COLUMNS = {"min_customers", "min_customer_share", "value"}


def get_engine():
    """Create a database engine from DATABASE_URL in .env."""
    load_dotenv(PROJECT_DIR / ".env")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set in .env")
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url)


def read_seed(table):
    """Read one CSV and convert text to the right Python types."""
    df = pd.read_csv(
        SEEDS_DIR / f"{table}.csv",
        dtype=str,
        keep_default_na=False,   # only truly empty cells are missing
        na_values=[""],
    )
    for col in df.columns:
        if col in BOOLEAN_COLUMNS:
            df[col] = df[col].map({"true": True, "false": False})
        elif col in NUMERIC_COLUMNS:
            df[col] = pd.to_numeric(df[col])
    # Missing values must be None so the database stores NULL
    return df.astype(object).where(df.notna(), None)


def main():
    engine = get_engine()
    seeds = {table: read_seed(table) for table in TABLES}

    # Check: every labelled ticket exists in the mart
    with engine.connect() as conn:
        existing = set(pd.read_sql("SELECT ticket_id FROM mart.fact_ticket", conn)["ticket_id"])
    missing = sorted(set(seeds["ticket_label"]["ticket_id"]) - existing)
    if missing:
        raise SystemExit(f"Stopped: ticket_label.csv has unknown ticket_id(s): {missing}")

    # Replace all reference data in one transaction
    with engine.begin() as conn:
        for table in reversed(TABLES):
            conn.execute(text(f"DELETE FROM ref.{table}"))
        for table in TABLES:
            seeds[table].to_sql(table, conn, schema="ref", if_exists="append", index=False)

    # Verify: database row counts match the CSV files
    lines = [
        "load_ref.py - output",
        f"Run at: {datetime.now():%Y-%m-%d %H:%M:%S}",
        "",
        f"{'table':<18}{'csv_rows':>10}{'db_rows':>10}  check",
    ]
    all_ok = True
    with engine.connect() as conn:
        for table in TABLES:
            db_rows = conn.execute(text(f"SELECT COUNT(*) FROM ref.{table}")).scalar()
            csv_rows = len(seeds[table])
            ok = db_rows == csv_rows
            all_ok &= ok
            lines.append(f"{table:<18}{csv_rows:>10}{db_rows:>10}  {'OK' if ok else 'MISMATCH'}")
    lines += ["", f"Labelled tickets found in mart.fact_ticket: {len(seeds['ticket_label'])}/{len(seeds['ticket_label'])}",
              f"Result: {'OK' if all_ok else 'CHECK FAILED'}"]

    report = "\n".join(lines)
    print(report)
    OUTPUT_FILE.parent.mkdir(exist_ok=True)
    OUTPUT_FILE.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()