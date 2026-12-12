-- 05_mart.sql
-- Mart layer: star schema built from staging.tickets. 2 dimension tables and 1 fact table for 1st iterative cycle.
--
-- Table          Grain                 Rows  Notes
-- -------------  --------------------  ----  ----------------------------------
-- dim_date       one row per day      ~4017  Jan 1 five years ago to Dec 31 five years ahead
-- dim_customer   one row per customer    27  includes attributes like segment, revenue, country and customer_key(surrogate key)
-- fact_ticket    one row per ticket     100  links to both dimensions
--
-- Runs as one transaction: if anything fails, nothing changes.

BEGIN;

DROP TABLE IF EXISTS mart.fact_ticket;
DROP TABLE IF EXISTS mart.dim_customer;
DROP TABLE IF EXISTS mart.dim_date;

-- 1. Date dimension: one row per day, five full years before and after the current year
CREATE TABLE mart.dim_date (
    date_key     INTEGER PRIMARY KEY,      -- e.g. 20260702
    full_date    DATE NOT NULL UNIQUE,
    day_of_week  SMALLINT NOT NULL,        -- 1 = Monday ... 7 = Sunday
    day_name     TEXT NOT NULL,
    is_weekend   BOOLEAN NOT NULL,
    week_start   DATE NOT NULL,            -- Monday of that week
    month_name   TEXT NOT NULL
);

INSERT INTO mart.dim_date
SELECT
    TO_CHAR(d, 'YYYYMMDD')::INTEGER,
    d::DATE,
    EXTRACT(ISODOW FROM d)::SMALLINT,
    TRIM(TO_CHAR(d, 'Day')),
    EXTRACT(ISODOW FROM d) IN (6, 7),
    DATE_TRUNC('week', d)::DATE,
    TRIM(TO_CHAR(d, 'Month'))
FROM GENERATE_SERIES(
    DATE_TRUNC('year', CURRENT_DATE) - INTERVAL '5 years',                    -- Jan 1, five years ago
    DATE_TRUNC('year', CURRENT_DATE) + INTERVAL '6 years' - INTERVAL '1 day', -- Dec 31, five years ahead
    INTERVAL '1 day'
) AS d;

-- 2. Customer dimension: one row per customer
CREATE TABLE mart.dim_customer (
    customer_key         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_name        TEXT NOT NULL UNIQUE,
    customer_segment     TEXT,
    monthly_revenue_usd  INTEGER,
    country              TEXT
);

INSERT INTO mart.dim_customer (customer_name, customer_segment, monthly_revenue_usd, country)
SELECT DISTINCT customer_name, customer_segment, monthly_revenue_usd, country
FROM staging.tickets
ORDER BY customer_name;

-- 3. Ticket fact: one row per ticket
CREATE TABLE mart.fact_ticket (
    ticket_id              TEXT PRIMARY KEY,
    customer_key           INTEGER NOT NULL REFERENCES mart.dim_customer (customer_key),
    created_date_key       INTEGER NOT NULL REFERENCES mart.dim_date (date_key),
    created_at             TIMESTAMP NOT NULL,
    created_hour           SMALLINT NOT NULL,
    product                TEXT NOT NULL,
    ticket_subject         TEXT,
    ticket_body            TEXT NOT NULL,
    status                 TEXT NOT NULL,
    is_resolved            BOOLEAN NOT NULL,
    resolution_time_hours  NUMERIC(6,1),
    resolved_at            TIMESTAMP,
    csat_score             SMALLINT
);

INSERT INTO mart.fact_ticket
SELECT
    t.ticket_id,
    c.customer_key,
    TO_CHAR(t.created_at, 'YYYYMMDD')::INTEGER,
    t.created_at,
    EXTRACT(HOUR FROM t.created_at)::SMALLINT,
    t.product,
    t.ticket_subject,
    t.ticket_body,
    t.status,
    t.status = 'resolved',
    t.resolution_time_hours,
    t.created_at + t.resolution_time_hours * INTERVAL '1 hour',
    t.csat_score
FROM staging.tickets t
JOIN mart.dim_customer c ON c.customer_name = t.customer_name;

COMMIT;

-- 4. Reconciliation checks (expect: 4017 / 27 / 100 / 100 in 2026)
SELECT
    (SELECT COUNT(*) FROM mart.dim_date)      AS dim_date_rows,
    (SELECT COUNT(*) FROM mart.dim_customer)  AS dim_customer_rows,
    (SELECT COUNT(*) FROM staging.tickets)    AS staging_rows,
    (SELECT COUNT(*) FROM mart.fact_ticket)   AS fact_ticket_rows;

-- 5. Date range check: all ticket dates must fall inside dim_date
SELECT
    (SELECT MIN(created_at)::DATE FROM staging.tickets) AS min_ticket_date,
    (SELECT MAX(created_at)::DATE FROM staging.tickets) AS max_ticket_date,
    (SELECT MIN(full_date) FROM mart.dim_date)          AS dim_date_start,
    (SELECT MAX(full_date) FROM mart.dim_date)          AS dim_date_end,
    (SELECT MIN(created_at)::DATE FROM staging.tickets) >= (SELECT MIN(full_date) FROM mart.dim_date)
    AND
    (SELECT MAX(created_at)::DATE FROM staging.tickets) <= (SELECT MAX(full_date) FROM mart.dim_date)
                                                        AS all_dates_in_range;