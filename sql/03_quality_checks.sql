-- 03_quality_checks.sql
-- Consistency checks on raw.tickets (not covered in Power Query).
-- Each check counts problem rows. Expected result: 0 for every check.

SELECT 'customer_name: same customer, different spelling' AS check_name,
       COUNT(*) AS issues
FROM (
    SELECT LOWER(TRIM(customer_name))
    FROM raw.tickets
    GROUP BY LOWER(TRIM(customer_name))
    HAVING COUNT(DISTINCT customer_name) > 1
) t

UNION ALL
SELECT 'customer_segment: more than one value per customer', COUNT(*)
FROM (
    SELECT customer_name FROM raw.tickets
    GROUP BY customer_name
    HAVING COUNT(DISTINCT customer_segment) > 1
) t

UNION ALL
SELECT 'monthly_revenue_usd: more than one value per customer', COUNT(*)
FROM (
    SELECT customer_name FROM raw.tickets
    GROUP BY customer_name
    HAVING COUNT(DISTINCT monthly_revenue_usd) > 1
) t

UNION ALL
SELECT 'country: more than one value per customer', COUNT(*)
FROM (
    SELECT customer_name FROM raw.tickets
    GROUP BY customer_name
    HAVING COUNT(DISTINCT country) > 1
) t

UNION ALL
SELECT 'resolution_time_hours / csat_score: has value but open or pending', COUNT(*)
FROM raw.tickets
WHERE status IN ('open', 'pending')
  AND (resolution_time_hours IS NOT NULL OR csat_score IS NOT NULL)

UNION ALL
SELECT 'resolution_time_hours: missing but resolved', COUNT(*)
FROM raw.tickets
WHERE status = 'resolved'
  AND resolution_time_hours IS NULL;