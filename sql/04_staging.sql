-- 04_staging.sql
-- Staging layer: typed and cleaned copy of raw.tickets. No business logic.
--
-- All columns: trim spaces; empty string -> NULL.
-- Rejected rows go to staging.tickets_rejected with the reason(s);
-- the script keeps running. Clean rows go to staging.tickets.
--
-- Column                 Type          Fix                 Reject if
-- ---------------------  ------------  ------------------  ------------------------------------------
-- ticket_id              TEXT                              null; duplicate; not TKT- + digits
-- created_at             TIMESTAMP                         null; invalid datetime; later than now
-- customer_name          TEXT          one spelling per    null
--                                      customer
-- customer_segment       TEXT                              not SMB/Mid-Market; >1 value per customer
-- monthly_revenue_usd    INTEGER                           not positive integer; >1 value per customer
-- country                TEXT                              not Canada/United States; >1 value per customer
-- product                TEXT                              null; not Account/Cards/FX/Payments
-- ticket_subject         TEXT                              (no rules)
-- ticket_body            TEXT                              null
-- status                 TEXT          lower case          null; not resolved/open/pending
-- resolution_time_hours  NUMERIC(6,1)                      not positive; value when open/pending;
--                                                          missing when resolved
-- csat_score             SMALLINT                          not 1-5; value when open/pending
--
-- Not checked: product vs ticket_body (AI classification later);
-- revenue threshold between segments (no business rule).
-- Table constraints repeat the rules as a safety net. Runs as one
-- transaction: if anything fails, nothing changes.

BEGIN;

DROP TABLE IF EXISTS staging.tickets_rejected;
DROP TABLE IF EXISTS staging.tickets;

-- 1. Clean formats (text only, nothing cast yet)
CREATE TEMP TABLE t_clean AS
SELECT
    NULLIF(TRIM(ticket_id), '')             AS ticket_id,
    NULLIF(TRIM(created_at), '')            AS created_at,
    NULLIF(TRIM(customer_name), '')         AS customer_name,
    NULLIF(TRIM(customer_segment), '')      AS customer_segment,
    NULLIF(TRIM(monthly_revenue_usd), '')   AS monthly_revenue_usd,
    NULLIF(TRIM(country), '')               AS country,
    NULLIF(TRIM(product), '')               AS product,
    NULLIF(TRIM(ticket_subject), '')        AS ticket_subject,
    NULLIF(TRIM(ticket_body), '')           AS ticket_body,
    LOWER(NULLIF(TRIM(status), ''))         AS status,
    NULLIF(TRIM(resolution_time_hours), '') AS resolution_time_hours,
    NULLIF(TRIM(csat_score), '')            AS csat_score
FROM raw.tickets;

-- 2. One spelling per customer: use the most common spelling
--    among names that only differ by case
UPDATE t_clean c
SET customer_name = s.standard_name
FROM (
    SELECT DISTINCT ON (LOWER(customer_name))
           LOWER(customer_name) AS name_key,
           customer_name        AS standard_name
    FROM t_clean
    WHERE customer_name IS NOT NULL
    GROUP BY LOWER(customer_name), customer_name
    ORDER BY LOWER(customer_name), COUNT(*) DESC, customer_name
) s
WHERE LOWER(c.customer_name) = s.name_key;

-- 3. Check every rule and collect the reasons a row fails
CREATE TEMP TABLE t_checked AS
SELECT
    c.*,
    ARRAY_REMOVE(ARRAY[
        -- ticket_id
        CASE WHEN c.ticket_id IS NULL THEN 'ticket_id: missing' END,
        CASE WHEN c.ticket_id !~ '^TKT-[0-9]+$' THEN 'ticket_id: invalid format' END,
        CASE WHEN COUNT(*) OVER (PARTITION BY c.ticket_id) > 1 THEN 'ticket_id: duplicate' END,
        -- created_at
        CASE WHEN c.created_at IS NULL THEN 'created_at: missing' END,
        CASE WHEN NOT pg_input_is_valid(c.created_at, 'timestamp')
             THEN 'created_at: invalid datetime' END,
        CASE WHEN pg_input_is_valid(c.created_at, 'timestamp')
              AND c.created_at::TIMESTAMP > LOCALTIMESTAMP
             THEN 'created_at: in the future' END,
        -- customer_name
        CASE WHEN c.customer_name IS NULL THEN 'customer_name: missing' END,
        -- customer_segment
        CASE WHEN c.customer_segment NOT IN ('SMB', 'Mid-Market')
             THEN 'customer_segment: not an allowed value' END,
        CASE WHEN MIN(c.customer_segment) OVER (PARTITION BY c.customer_name)
               <> MAX(c.customer_segment) OVER (PARTITION BY c.customer_name)
             THEN 'customer_segment: more than one value per customer' END,
        -- monthly_revenue_usd
        CASE WHEN NOT pg_input_is_valid(c.monthly_revenue_usd, 'integer')
              OR c.monthly_revenue_usd !~ '^[0-9]+$' OR c.monthly_revenue_usd ~ '^0+$'
             THEN 'monthly_revenue_usd: not a positive integer' END,
        CASE WHEN MIN(c.monthly_revenue_usd) OVER (PARTITION BY c.customer_name)
               <> MAX(c.monthly_revenue_usd) OVER (PARTITION BY c.customer_name)
             THEN 'monthly_revenue_usd: more than one value per customer' END,
        -- country
        CASE WHEN c.country NOT IN ('Canada', 'United States')
             THEN 'country: not an allowed value' END,
        CASE WHEN MIN(c.country) OVER (PARTITION BY c.customer_name)
               <> MAX(c.country) OVER (PARTITION BY c.customer_name)
             THEN 'country: more than one value per customer' END,
        -- product
        CASE WHEN c.product IS NULL THEN 'product: missing' END,
        CASE WHEN c.product NOT IN ('Account', 'Cards', 'FX', 'Payments')
             THEN 'product: not an allowed value' END,
        -- ticket_body
        CASE WHEN c.ticket_body IS NULL THEN 'ticket_body: missing' END,
        -- status
        CASE WHEN c.status IS NULL THEN 'status: missing' END,
        CASE WHEN c.status NOT IN ('resolved', 'open', 'pending')
             THEN 'status: not an allowed value' END,
        CASE WHEN c.status IN ('open', 'pending') AND c.resolution_time_hours IS NOT NULL
             THEN 'resolution_time_hours: must be null when open or pending' END,
        CASE WHEN c.status IN ('open', 'pending') AND c.csat_score IS NOT NULL
             THEN 'csat_score: must be null when open or pending' END,
        CASE WHEN c.status = 'resolved' AND c.resolution_time_hours IS NULL
             THEN 'resolution_time_hours: missing for resolved ticket' END,
        -- resolution_time_hours
        CASE WHEN NOT pg_input_is_valid(c.resolution_time_hours, 'numeric(6,1)')
              OR c.resolution_time_hours !~ '^[0-9]+(\.[0-9]+)?$'
              OR c.resolution_time_hours ~ '^0+(\.0+)?$'
             THEN 'resolution_time_hours: not a positive number' END,
        -- csat_score
        CASE WHEN c.csat_score !~ '^[1-5]$'
             THEN 'csat_score: not an integer from 1 to 5' END
    ], NULL) AS reject_reasons
FROM t_clean c;

-- 4. Rows that break any rule: keep them for review
CREATE TABLE staging.tickets_rejected AS
SELECT *, ARRAY_TO_STRING(reject_reasons, '; ') AS reject_reason
FROM t_checked
WHERE CARDINALITY(reject_reasons) > 0;

ALTER TABLE staging.tickets_rejected DROP COLUMN reject_reasons;

-- 5. Clean rows: create the typed table with constraints, then load
CREATE TABLE staging.tickets (
    ticket_id             TEXT PRIMARY KEY CHECK (ticket_id ~ '^TKT-[0-9]+$'),
    created_at            TIMESTAMP NOT NULL,
    customer_name         TEXT NOT NULL,
    customer_segment      TEXT CHECK (customer_segment IN ('SMB', 'Mid-Market')),
    monthly_revenue_usd   INTEGER CHECK (monthly_revenue_usd > 0),
    country               TEXT CHECK (country IN ('Canada', 'United States')),
    product               TEXT NOT NULL
                          CHECK (product IN ('Account', 'Cards', 'FX', 'Payments')),
    ticket_subject        TEXT,
    ticket_body           TEXT NOT NULL,
    status                TEXT NOT NULL CHECK (status IN ('resolved', 'open', 'pending')),
    resolution_time_hours NUMERIC(6,1) CHECK (resolution_time_hours > 0),
    csat_score            SMALLINT CHECK (csat_score BETWEEN 1 AND 5),
    CHECK (status = 'resolved' OR (resolution_time_hours IS NULL AND csat_score IS NULL)),
    CHECK (status <> 'resolved' OR resolution_time_hours IS NOT NULL)
);

INSERT INTO staging.tickets
SELECT
    ticket_id,
    created_at::TIMESTAMP,
    customer_name,
    customer_segment,
    monthly_revenue_usd::INTEGER,
    country,
    product,
    ticket_subject,
    ticket_body,
    status,
    resolution_time_hours::NUMERIC(6,1),
    csat_score::SMALLINT
FROM t_checked
WHERE CARDINALITY(reject_reasons) = 0;

DROP TABLE t_checked;
DROP TABLE t_clean;

COMMIT;

-- Verify
SELECT
    (SELECT COUNT(*) FROM raw.tickets)               AS raw_rows,
    (SELECT COUNT(*) FROM staging.tickets)           AS staging_rows,
    (SELECT COUNT(*) FROM staging.tickets_rejected)  AS rejected_rows;