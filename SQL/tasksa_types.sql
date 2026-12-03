--действия, классифицированные по заданиям
SELECT 
    action, 
    subaction, 
    COUNT(*) as step_count
FROM v_dataset_steps
WHERE action IS NOT NULL
GROUP BY action, subaction
ORDER BY action, step_count DESC;
