/* ============================================================
   07_incident.sql
   Purpose : Detect incidents (several customers reporting the same
             problem) and grade them SEV1-SEV4.
   Inputs  : mart.fact_ticket      ticket time, customer, resolved flag
             mart.ticket_ai        ticket category and type from the AI
                                   (source of classification, set in
                                   ticket_class; ref.ticket_label can be
                                   used instead to test with human labels)
             ref.issue_category    is_money_movement
             ref.incident_rule     max_gap_hours (24)
             ref.severity_level    SEV1-SEV4 thresholds
             mart.dim_customer     active customers (denominator)
   Logic   : 1. Keep incident and security tickets.
             2. Same category, sorted by time: a gap longer than
                max_gap_hours starts a new group.
             3. For each group, find when the 2nd, 3rd ... customer
                first reported (customers counted once).
             4. A severity level is reached when the number of customers
                meets its threshold (money rule and share rule applied).
                Highest level reached = severity. Groups that reach no
                level are not incidents.
             Security groups with 3+ customers are SEV1 (see design doc).
   Outputs : mart.incident         one row per incident
             mart.incident_ticket  one row per ticket in an incident
   Run     : after 05_mart.sql, 06_ref_tables.sql, src/load_ref.py
             and src/ai_classify.py
   ============================================================ */

BEGIN;

DROP TABLE IF EXISTS mart.incident_ticket;
DROP TABLE IF EXISTS mart.incident;

CREATE TABLE mart.incident (
    incident_id         VARCHAR(60)   PRIMARY KEY,   -- category + start time
    category_code       VARCHAR(40)   NOT NULL,
    product_area        VARCHAR(40)   NOT NULL,
    issue_category      VARCHAR(80)   NOT NULL,
    is_money_movement   BOOLEAN       NOT NULL,
    started_at          TIMESTAMP     NOT NULL,      -- first ticket
    ended_at            TIMESTAMP     NOT NULL,      -- last ticket
    ticket_count        INTEGER       NOT NULL,
    customer_count      INTEGER       NOT NULL,
    customer_share      NUMERIC(4,3)  NOT NULL,      -- of active customers
    open_ticket_count   INTEGER       NOT NULL,
    status              VARCHAR(10)   NOT NULL CHECK (status IN ('Open', 'Resolved')),
    severity            VARCHAR(4)    NOT NULL CHECK (severity IN ('SEV1', 'SEV2', 'SEV3', 'SEV4')),
    sev4_at             TIMESTAMP,                   -- when each level was first reached
    sev3_at             TIMESTAMP,
    sev2_at             TIMESTAMP,
    sev1_at             TIMESTAMP
);

CREATE TABLE mart.incident_ticket (
    ticket_id    VARCHAR(20)  PRIMARY KEY,           -- a ticket is in at most one incident
    incident_id  VARCHAR(60)  NOT NULL REFERENCES mart.incident (incident_id)
);

-- Step 1-2: classify, filter and group tickets
CREATE TEMP TABLE t_grouped ON COMMIT DROP AS
WITH ticket_class AS (
    -- Classification source: AI results (mart.ticket_ai).
    -- To test with human labels instead, use: FROM ref.ticket_label
    SELECT ticket_id, category_code, ticket_type
    FROM mart.ticket_ai
    WHERE status = 'classified'
),
rule AS (
    SELECT value AS max_gap_hours
    FROM ref.incident_rule
    WHERE parameter = 'max_gap_hours'
),
eligible AS (
    SELECT f.ticket_id, f.customer_key, f.created_at, f.is_resolved,
           c.category_code, c.ticket_type
    FROM mart.fact_ticket f
    JOIN ticket_class c ON c.ticket_id = f.ticket_id
    WHERE c.ticket_type IN ('incident', 'security')
),
flagged AS (
    SELECT e.*,
           CASE WHEN LAG(e.created_at) OVER w IS NULL
                  OR e.created_at - LAG(e.created_at) OVER w > r.max_gap_hours * INTERVAL '1 hour'
                THEN 1 ELSE 0 END AS new_group
    FROM eligible e
    CROSS JOIN rule r
    WINDOW w AS (PARTITION BY e.category_code ORDER BY e.created_at, e.ticket_id)
),
numbered AS (
    SELECT *,
           SUM(new_group) OVER (PARTITION BY category_code
                                ORDER BY created_at, ticket_id) AS group_no
    FROM flagged
)
SELECT *,
       category_code || '-' ||
       TO_CHAR(MIN(created_at) OVER (PARTITION BY category_code, group_no),
               'YYYYMMDD-HH24MI') AS incident_id
FROM numbered;

-- Step 3-4: summarise groups, grade them, keep only incidents
INSERT INTO mart.incident
WITH active AS (
    SELECT COUNT(*) AS customers FROM mart.dim_customer
),
summary AS (
    SELECT incident_id, category_code,
           MIN(created_at)                         AS started_at,
           MAX(created_at)                         AS ended_at,
           COUNT(*)                                AS ticket_count,
           COUNT(DISTINCT customer_key)            AS customer_count,
           COUNT(*) FILTER (WHERE NOT is_resolved) AS open_ticket_count,
           BOOL_OR(ticket_type = 'security')       AS is_security
    FROM t_grouped
    GROUP BY incident_id, category_code
),
customer_order AS (
    -- When each customer first reported, and in which order (1st, 2nd, 3rd ...)
    SELECT incident_id, first_at,
           ROW_NUMBER() OVER (PARTITION BY incident_id ORDER BY first_at) AS nth_customer
    FROM (SELECT incident_id, customer_key, MIN(created_at) AS first_at
          FROM t_grouped
          GROUP BY incident_id, customer_key) x
),
levels AS (
    -- Each level that applies and the customer count needed to reach it
    SELECT s.incident_id, l.severity,
           CASE WHEN l.severity = 'SEV1' AND s.is_security
                THEN l.min_customers
                ELSE GREATEST(l.min_customers,
                              CEIL(COALESCE(l.min_customer_share, 0) * a.customers))::INT
           END AS customers_needed
    FROM summary s
    JOIN ref.issue_category ic ON ic.category_code = s.category_code
    CROSS JOIN active a
    JOIN ref.severity_level l
      ON l.requires_money_movement IS NULL
      OR l.requires_money_movement = ic.is_money_movement
      OR (l.severity = 'SEV1' AND s.is_security)
),
reached AS (
    -- Time the needed customer reported; no row = level not reached
    SELECT lv.incident_id, lv.severity, co.first_at AS reached_at
    FROM levels lv
    JOIN customer_order co
      ON co.incident_id = lv.incident_id
     AND co.nth_customer = lv.customers_needed
)
SELECT s.incident_id, s.category_code, ic.product_area, ic.issue_category,
       ic.is_money_movement, s.started_at, s.ended_at, s.ticket_count,
       s.customer_count,
       ROUND(s.customer_count::NUMERIC / a.customers, 3)       AS customer_share,
       s.open_ticket_count,
       CASE WHEN s.open_ticket_count > 0 THEN 'Open' ELSE 'Resolved' END,
       MIN(r.severity)                                         AS severity,  -- SEV1 sorts first
       MAX(r.reached_at) FILTER (WHERE r.severity = 'SEV4')    AS sev4_at,
       MAX(r.reached_at) FILTER (WHERE r.severity = 'SEV3')    AS sev3_at,
       MAX(r.reached_at) FILTER (WHERE r.severity = 'SEV2')    AS sev2_at,
       MAX(r.reached_at) FILTER (WHERE r.severity = 'SEV1')    AS sev1_at
FROM summary s
JOIN reached r ON r.incident_id = s.incident_id
JOIN ref.issue_category ic ON ic.category_code = s.category_code
CROSS JOIN active a
GROUP BY s.incident_id, s.category_code, ic.product_area, ic.issue_category,
         ic.is_money_movement, s.started_at, s.ended_at, s.ticket_count,
         s.customer_count, a.customers, s.open_ticket_count;

-- Link tickets to their incident
INSERT INTO mart.incident_ticket (ticket_id, incident_id)
SELECT g.ticket_id, g.incident_id
FROM t_grouped g
JOIN mart.incident i ON i.incident_id = g.incident_id;

COMMIT;

-- ============================================================
-- Verification (run one query at a time)
-- ============================================================

-- Check 1: incidents found. Expect 2 rows, both SEV2:
--          CRD_DECLINE 14 tickets / 12 customers, RCV_DELAYED 9 / 8
SELECT incident_id, issue_category, severity, ticket_count, customer_count,
       customer_share, status, started_at, ended_at
FROM mart.incident
ORDER BY severity, started_at;

-- Check 2: early warning. Expect about 7.1 hours (cards) and 11.0 hours (wires)
SELECT incident_id, sev4_at, sev2_at,
       ROUND(EXTRACT(EPOCH FROM sev2_at - sev4_at) / 3600, 1) AS warning_hours
FROM mart.incident
ORDER BY started_at;

-- Check 3: tickets linked. Expect 23 (14 + 9)
SELECT COUNT(*) AS linked_tickets FROM mart.incident_ticket;