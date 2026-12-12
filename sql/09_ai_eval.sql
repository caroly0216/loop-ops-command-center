/* ============================================================
   09_ai_eval.sql
   Purpose : Compare the AI classification (mart.ticket_ai) with the
             human labels (ref.ticket_label).
   Output  : mart.v_ai_vs_label  one row per ticket: label, AI result,
                                 and whether category and type match.
                                 The app can show disagreements from it.
   Metrics : category accuracy, ticket-type accuracy, security recall.
   Run     : after src/ai_classify.py
   ============================================================ */

CREATE OR REPLACE VIEW mart.v_ai_vs_label AS
SELECT l.ticket_id,
       l.category_code                        AS label_category,
       a.category_code                        AS ai_category,
       l.ticket_type                          AS label_type,
       a.ticket_type                          AS ai_type,
       a.status                               AS ai_status,
       (a.category_code = l.category_code)    AS category_match,
       (a.ticket_type   = l.ticket_type)      AS type_match,
       l.label_note,
       a.reason                               AS ai_reason
FROM ref.ticket_label l
LEFT JOIN mart.ticket_ai a ON a.ticket_id = l.ticket_id;

-- ============================================================
-- Verification (run one query at a time)
-- ============================================================

-- Check 1: headline metrics
SELECT
    COUNT(*)                                              AS labelled_tickets,
    COUNT(*) FILTER (WHERE ai_status = 'classified')      AS ai_classified,
    COUNT(*) FILTER (WHERE category_match)                AS category_correct,
    ROUND(100.0 * COUNT(*) FILTER (WHERE category_match) / COUNT(*), 1)
                                                          AS category_accuracy_pct,
    COUNT(*) FILTER (WHERE type_match)                    AS type_correct,
    ROUND(100.0 * COUNT(*) FILTER (WHERE type_match) / COUNT(*), 1)
                                                          AS type_accuracy_pct,
    COUNT(*) FILTER (WHERE label_type = 'security')       AS security_labelled,
    COUNT(*) FILTER (WHERE label_type = 'security' AND ai_type = 'security')
                                                          AS security_found
FROM mart.v_ai_vs_label;

-- Check 2: type accuracy by label type (where does the AI struggle?)
SELECT label_type,
       COUNT(*)                                   AS tickets,
       COUNT(*) FILTER (WHERE type_match)         AS ai_agrees,
       ROUND(100.0 * COUNT(*) FILTER (WHERE type_match) / COUNT(*), 1) AS agree_pct
FROM mart.v_ai_vs_label
GROUP BY label_type
ORDER BY tickets DESC;

-- Check 3: disagreements, for manual review
SELECT ticket_id, label_category, ai_category, label_type, ai_type, ai_reason
FROM mart.v_ai_vs_label
WHERE NOT category_match OR NOT type_match OR ai_status IS DISTINCT FROM 'classified'
ORDER BY ticket_id;

-- Check 4: how the AI spread impact and urgency (not labelled; review P1/P2 by hand)
SELECT impact, urgency, COUNT(*) AS tickets
FROM mart.ticket_ai
GROUP BY impact, urgency
ORDER BY CASE impact  WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END,
         CASE urgency WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END;