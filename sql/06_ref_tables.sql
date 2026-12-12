/* ============================================================
   06_ref_tables.sql
   Purpose : Create the reference tables (schema ref).
             This file only creates empty tables and constraints.
             Data comes from the CSV files in seeds/ and is loaded
             by src/load_ref.py.
   Tables  : ref.issue_category   89 categories the AI chooses from
             ref.priority_matrix   impact x urgency -> P1-P4
             ref.severity_level    SEV1-SEV4 thresholds
             ref.incident_rule     incident grouping parameters
             ref.ticket_label      human labels (answer key for the AI)
   Note    : ref.ticket_label has no foreign key to mart.fact_ticket,
             so the ref and mart layers can be rebuilt independently.
             src/load_ref.py checks that every labelled ticket exists.
   Run     : connected to loop_challenge, after 05_mart.sql
   ============================================================ */

BEGIN;

CREATE SCHEMA IF NOT EXISTS ref;

-- Drop tables that reference others first
DROP TABLE IF EXISTS ref.ticket_label;
DROP TABLE IF EXISTS ref.incident_rule;
DROP TABLE IF EXISTS ref.severity_level;
DROP TABLE IF EXISTS ref.priority_matrix;
DROP TABLE IF EXISTS ref.issue_category;

-- 1. Issue categories
CREATE TABLE ref.issue_category (
    category_code        VARCHAR(40)  PRIMARY KEY,
    product_area         VARCHAR(40)  NOT NULL
        CHECK (product_area IN ('Onboarding', 'Account Settings', 'Accounts',
                                'Receive Payments', 'Send Payments', 'FX', 'Cards',
                                'Credit & Capital', 'Expense Management', 'Integrations',
                                'Perks & Referrals', 'Security & Compliance',
                                'Platform', 'Other')),
    issue_category       VARCHAR(80)  NOT NULL,
    description          TEXT         NOT NULL,
    default_ticket_type  VARCHAR(20)
        CHECK (default_ticket_type IN ('question', 'service_request', 'incident',
                                       'complaint', 'security')),
    default_impact       VARCHAR(10)
        CHECK (default_impact IN ('High', 'Medium', 'Low')),
    is_money_movement    BOOLEAN      NOT NULL,
    has_loop_deadline    BOOLEAN      NOT NULL,
    -- Only OTHER may leave type and impact empty
    CHECK ((default_ticket_type IS NOT NULL AND default_impact IS NOT NULL)
           OR category_code = 'OTHER')
);

-- 2. Priority matrix
CREATE TABLE ref.priority_matrix (
    impact    VARCHAR(10) NOT NULL CHECK (impact  IN ('High', 'Medium', 'Low')),
    urgency   VARCHAR(10) NOT NULL CHECK (urgency IN ('High', 'Medium', 'Low')),
    priority  VARCHAR(2)  NOT NULL CHECK (priority IN ('P1', 'P2', 'P3', 'P4')),
    PRIMARY KEY (impact, urgency)
);

-- 3. Severity levels
CREATE TABLE ref.severity_level (
    severity                 VARCHAR(4)   PRIMARY KEY
        CHECK (severity IN ('SEV1', 'SEV2', 'SEV3', 'SEV4')),
    requires_money_movement  BOOLEAN,                       -- NULL = any
    min_customers            INTEGER      NOT NULL CHECK (min_customers >= 1),
    min_customer_share       NUMERIC(4,3)                    -- NULL = no share rule
        CHECK (min_customer_share > 0 AND min_customer_share <= 1),
    description              TEXT         NOT NULL
);

-- 4. Incident grouping parameters
CREATE TABLE ref.incident_rule (
    parameter    VARCHAR(40)  PRIMARY KEY,
    value        NUMERIC      NOT NULL CHECK (value > 0),
    description  TEXT         NOT NULL
);

-- 5. Human labels (answer key)
CREATE TABLE ref.ticket_label (
    ticket_id      VARCHAR(20)  PRIMARY KEY,
    category_code  VARCHAR(40)  NOT NULL
        REFERENCES ref.issue_category (category_code),
    ticket_type    VARCHAR(20)  NOT NULL
        CHECK (ticket_type IN ('question', 'service_request', 'incident',
                               'complaint', 'security')),
    label_note     TEXT
);

COMMIT;

-- ============================================================
-- Verification: expect 5 tables, all empty until load_ref.py runs
-- ============================================================
SELECT 'issue_category'  AS table_name, COUNT(*) AS row_count FROM ref.issue_category
UNION ALL SELECT 'priority_matrix', COUNT(*) FROM ref.priority_matrix
UNION ALL SELECT 'severity_level',  COUNT(*) FROM ref.severity_level
UNION ALL SELECT 'incident_rule',   COUNT(*) FROM ref.incident_rule
UNION ALL SELECT 'ticket_label',    COUNT(*) FROM ref.ticket_label;