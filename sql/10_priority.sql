/* ============================================================
   10_priority.sql
   Purpose : Give every ticket a priority (P1-P4) and rank open tickets
             into an escalation queue. This view feeds the app.
   Inputs  : mart.ticket_ai        AI impact and urgency
             ref.issue_category    has_loop_deadline, product_area
             ref.priority_matrix   impact x urgency -> P1-P4
             mart.fact_ticket      time, status, customer
             mart.dim_customer     customer name and segment
             mart.incident_ticket  link to an incident, if any
             mart.incident         incident severity
   Logic   : 1. urgency = AI urgency, raised to High when the category has
                a deadline set by Loop's terms (has_loop_deadline).
             2. priority = lookup of impact + final urgency in the matrix.
             3. waiting_hours: open tickets, measured to the end of the last
                day in the data (as_of); resolved tickets use their
                resolution time.
             4. queue_rank: open tickets only, by priority; within the same
                priority, security tickets first, then the longest wait.
   Output  : mart.v_ticket_priority  one row per ticket
   Run     : after 07_incident.sql and src/ai_classify.py
   ============================================================ */

CREATE OR REPLACE VIEW mart.v_ticket_priority AS
WITH as_of AS (
    -- End of the last day in the data, so the result does not change over time
    SELECT DATE_TRUNC('day', MAX(created_at)) + INTERVAL '1 day' AS as_of_at
    FROM mart.fact_ticket
),
base AS (
    SELECT f.ticket_id, f.created_at, f.status, f.is_resolved,
           f.resolution_time_hours,
           c.customer_name, c.customer_segment,
           a.category_code, ic.product_area, ic.issue_category,
           a.ticket_type, a.issue, a.summary, a.reason,
           a.deadline, a.amount, a.currency, a.subject_misleading,
           a.impact,
           a.urgency                                   AS ai_urgency,
           ic.has_loop_deadline,
           CASE WHEN ic.has_loop_deadline THEN 'High'
                ELSE a.urgency END                     AS urgency,
           it.incident_id, i.severity                  AS incident_severity,
           o.as_of_at
    FROM mart.fact_ticket f
    JOIN mart.dim_customer c     ON c.customer_key = f.customer_key
    JOIN mart.ticket_ai a        ON a.ticket_id = f.ticket_id
                                AND a.status = 'classified'
    JOIN ref.issue_category ic   ON ic.category_code = a.category_code
    LEFT JOIN mart.incident_ticket it ON it.ticket_id = f.ticket_id
    LEFT JOIN mart.incident i         ON i.incident_id = it.incident_id
    CROSS JOIN as_of o
)
SELECT b.ticket_id, b.created_at, b.status, b.is_resolved,
       b.customer_name, b.customer_segment,
       b.product_area, b.category_code, b.issue_category, b.ticket_type,
       b.issue, b.summary, b.reason, b.deadline, b.amount, b.currency,
       b.subject_misleading,
       b.impact, b.ai_urgency, b.has_loop_deadline, b.urgency,
       m.priority,
       b.incident_id, b.incident_severity,
       ROUND(CASE WHEN b.is_resolved THEN b.resolution_time_hours
                  ELSE EXTRACT(EPOCH FROM b.as_of_at - b.created_at) / 3600
             END, 1)                                   AS waiting_hours,
       CASE WHEN NOT b.is_resolved THEN
            ROW_NUMBER() OVER (PARTITION BY b.is_resolved
                               ORDER BY m.priority,
                                        (b.ticket_type = 'security') DESC,
                                        b.created_at)
       END                                             AS queue_rank
FROM base b
JOIN ref.priority_matrix m ON m.impact = b.impact AND m.urgency = b.urgency;

-- ============================================================
-- Verification (run one query at a time)
-- ============================================================

-- Check 1: tickets by priority. Expect the total to be 100
SELECT priority, COUNT(*) AS tickets,
       COUNT(*) FILTER (WHERE NOT is_resolved) AS open_tickets
FROM mart.v_ticket_priority
GROUP BY priority
ORDER BY priority;

-- Check 2: escalation queue (open tickets in the order to work them)
SELECT queue_rank, ticket_id, priority, ticket_type, impact, urgency, waiting_hours,
       customer_name, issue, incident_id
FROM mart.v_ticket_priority
WHERE NOT is_resolved
ORDER BY queue_rank;

-- Check 3: every P1 ticket, to review by hand
SELECT ticket_id, status, customer_name, category_code, impact, urgency,
       deadline, amount, currency, reason
FROM mart.v_ticket_priority
WHERE priority = 'P1'
ORDER BY created_at;

-- Check 4: urgency raised by a Loop deadline
SELECT ticket_id, category_code, ai_urgency, urgency, priority
FROM mart.v_ticket_priority
WHERE has_loop_deadline AND ai_urgency <> urgency;