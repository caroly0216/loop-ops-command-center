/* ============================================================
   08_ticket_ai.sql
   Purpose : Create the table that stores AI classification results.
             One row per ticket, written by src/ai_classify.py.
   Safety  : CREATE TABLE IF NOT EXISTS - rerunning this file never
             deletes AI results (they cost money to regenerate).
             To rebuild the table on purpose, drop it manually first.
   Notes   : No foreign key to ref.issue_category, because
             src/load_ref.py replaces reference rows and a foreign key
             would block that. ai_classify.py checks every code against
             the taxonomy before writing, and Check 2 below re-checks.
   Run     : after 06_ref_tables.sql
   ============================================================ */

CREATE TABLE IF NOT EXISTS mart.ticket_ai (
    ticket_id           VARCHAR(20)   PRIMARY KEY,
    category_code       VARCHAR(40)   NOT NULL,          -- OTHER when needs_review
    issue               TEXT,                            -- specific problem, <= 12 words
    ticket_type         VARCHAR(20)
        CHECK (ticket_type IN ('question', 'service_request', 'incident',
                               'complaint', 'security')),
    impact              VARCHAR(10)   CHECK (impact  IN ('High', 'Medium', 'Low')),
    urgency             VARCHAR(10)   CHECK (urgency IN ('High', 'Medium', 'Low')),
    deadline            TEXT,                            -- customer's words, or NULL
    amount              NUMERIC(14,2),
    currency            CHAR(3),
    summary             TEXT,
    subject_misleading  BOOLEAN,
    reason              TEXT,
    status              VARCHAR(20)   NOT NULL
        CHECK (status IN ('classified', 'needs_review')),
    error               TEXT,                            -- why it needs review
    model               VARCHAR(60)   NOT NULL,
    prompt_version      VARCHAR(20)   NOT NULL,
    input_tokens        INTEGER,
    output_tokens       INTEGER,
    classified_at       TIMESTAMP     NOT NULL DEFAULT NOW(),
    -- A classified row must have every judgement filled in
    CHECK (status = 'needs_review'
           OR (ticket_type IS NOT NULL AND impact IS NOT NULL
               AND urgency IS NOT NULL AND summary IS NOT NULL))
);

-- ============================================================
-- Verification (run one query at a time)
-- ============================================================

-- Check 1: rows by status. Expect 0 rows before ai_classify.py runs
SELECT status, COUNT(*) AS tickets
FROM mart.ticket_ai
GROUP BY status;

-- Check 2: codes not in the taxonomy. Expect 0 rows
SELECT a.ticket_id, a.category_code
FROM mart.ticket_ai a
LEFT JOIN ref.issue_category c ON c.category_code = a.category_code
WHERE c.category_code IS NULL;