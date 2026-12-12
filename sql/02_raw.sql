-- 02_raw.sql
-- Raw layer: holds the CSV exactly as received.
-- All columns are TEXT so nothing is changed or rejected at load time.
-- Creates the raw table. Run once in VS Code.
-- Data is loaded separately by src/load_raw.py.


DROP TABLE IF EXISTS raw.tickets;

CREATE TABLE raw.tickets (
    ticket_id             TEXT,
    created_at            TEXT,
    customer_name         TEXT,
    customer_segment      TEXT,
    monthly_revenue_usd   TEXT,
    country               TEXT,
    product               TEXT,
    ticket_subject        TEXT,
    ticket_body           TEXT,
    status                TEXT,
    resolution_time_hours TEXT,
    csat_score            TEXT
);