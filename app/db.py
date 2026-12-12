"""
db.py - every database query the app uses, in one place.

The app only READS the database (views and tables built by the SQL files).
It never calls the AI. Connection string comes from:
  1. Streamlit secrets (when deployed):  DATABASE_URL = "postgresql://..."
  2. .env in the project folder (local):  DATABASE_URL=postgresql://...
"""

import os
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _database_url():
    try:
        if "DATABASE_URL" in st.secrets:
            return st.secrets["DATABASE_URL"]
    except Exception:
        pass  # no secrets file locally
    load_dotenv(PROJECT_DIR / ".env")
    return os.getenv("DATABASE_URL")


@st.cache_resource
def get_engine():
    url = _database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True)


@st.cache_data(ttl=600, show_spinner=False)
def query(sql, params=None):
    """Run a read-only query and return a DataFrame (cached for 10 minutes)."""
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


# ---- Queries used by the pages ---------------------------------------------

def summary():
    return query("""
        SELECT
          (SELECT COUNT(*) FROM mart.fact_ticket)                                   AS tickets,
          (SELECT COUNT(*) FROM mart.v_ticket_priority WHERE NOT is_resolved)       AS open_tickets,
          (SELECT COUNT(*) FROM mart.v_ticket_priority
             WHERE NOT is_resolved AND priority = 'P1')                             AS open_p1,
          (SELECT COUNT(*) FROM mart.incident WHERE status = 'Open')                AS open_incidents,
          (SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE category_match) / COUNT(*), 0)
             FROM mart.v_ai_vs_label)                                               AS ai_match_pct,
          (SELECT MAX(created_at) FROM mart.fact_ticket)                            AS last_ticket_at
    """).iloc[0]


def incidents():
    return query("""
        SELECT i.*, (SELECT COUNT(*) FROM mart.dim_customer) AS active_customers
        FROM mart.incident i
        ORDER BY i.severity, i.started_at
    """)


def severity_levels():
    return query("SELECT * FROM ref.severity_level ORDER BY severity")


def incident_rule():
    return query("SELECT * FROM ref.incident_rule")


def incident_tickets(incident_id):
    return query("""
        SELECT p.created_at, p.ticket_id, p.customer_name, p.status, p.priority,
               p.issue, p.waiting_hours
        FROM mart.incident_ticket it
        JOIN mart.v_ticket_priority p ON p.ticket_id = it.ticket_id
        WHERE it.incident_id = :iid
        ORDER BY p.created_at
    """, {"iid": incident_id})


def daily_counts(category_code):
    return query("""
        SELECT DATE(created_at) AS day, COUNT(*) AS tickets
        FROM mart.v_ticket_priority
        WHERE category_code = :code
        GROUP BY DATE(created_at)
        ORDER BY day
    """, {"code": category_code})


def tickets():
    """Every classified ticket with its priority (one row per ticket)."""
    return query("""
        SELECT p.*, f.ticket_subject, f.ticket_body, f.product AS recorded_product,
               f.csat_score
        FROM mart.v_ticket_priority p
        JOIN mart.fact_ticket f ON f.ticket_id = p.ticket_id
        ORDER BY p.created_at
    """)


def default_impact(category_code):
    df = query("SELECT default_impact FROM ref.issue_category WHERE category_code = :c",
               {"c": category_code})
    return df.iloc[0, 0] if not df.empty else None


def customer_history(ticket_id):
    """Same customer's other tickets in the 7 days before this one."""
    return query("""
        SELECT o.created_at, o.ticket_id, o.ticket_subject, o.status
        FROM mart.fact_ticket t
        JOIN mart.fact_ticket o ON o.customer_key = t.customer_key
        WHERE t.ticket_id = :tid
          AND o.created_at <  t.created_at
          AND o.created_at >= t.created_at - INTERVAL '7 days'
        ORDER BY o.created_at
    """, {"tid": ticket_id})


def ai_vs_label():
    return query("SELECT * FROM mart.v_ai_vs_label ORDER BY ticket_id")


def priority_matrix():
    return query("SELECT * FROM ref.priority_matrix")


def taxonomy():
    return query("""
        SELECT c.product_area, c.category_code, c.issue_category,
               c.default_ticket_type, c.default_impact,
               c.is_money_movement, c.has_loop_deadline,
               COUNT(a.ticket_id) AS tickets_in_sample
        FROM ref.issue_category c
        LEFT JOIN mart.ticket_ai a ON a.category_code = c.category_code
        GROUP BY c.product_area, c.category_code, c.issue_category,
                 c.default_ticket_type, c.default_impact,
                 c.is_money_movement, c.has_loop_deadline
        ORDER BY c.product_area, c.category_code
    """)


def pipeline_counts():
    """Row counts for each layer. Each count is separate so one missing table
    does not hide the others."""
    steps = [
        ("Raw tickets", "SELECT COUNT(*) FROM raw.tickets"),
        ("Staging tickets", "SELECT COUNT(*) FROM staging.tickets"),
        ("Rejected rows", "SELECT COUNT(*) FROM staging.tickets_rejected"),
        ("Fact tickets", "SELECT COUNT(*) FROM mart.fact_ticket"),
        ("AI classified", "SELECT COUNT(*) FROM mart.ticket_ai WHERE status = 'classified'"),
        ("AI needs review", "SELECT COUNT(*) FROM mart.ticket_ai WHERE status = 'needs_review'"),
        ("Incidents", "SELECT COUNT(*) FROM mart.incident"),
    ]
    rows = []
    for name, sql in steps:
        try:
            rows.append((name, int(query(sql).iloc[0, 0])))
        except Exception:
            rows.append((name, None))
    return pd.DataFrame(rows, columns=["step", "rows"])