-- Active: 1793629675644@@localhost@5432@ata_logs_import
-- харнесы, количество попыток, скор, средний скор, полностью пройденные попытки
SELECT 
    harness,
    COUNT(*) AS total_attempts,
    COUNT(task_score) AS has_score,
    ROUND(AVG(task_score)::numeric, 3) AS avg_score,
    SUM(CASE WHEN full_pass = true THEN 1 ELSE 0 END) AS full_passes
FROM v_chain_attempts
GROUP BY harness
ORDER BY total_attempts DESC;