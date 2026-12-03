SELECT 
  is_canary,
  model_identifier,
  COUNT(*) AS n
FROM v_chain_attempts
WHERE is_canary = true
GROUP BY is_canary, model_identifier
ORDER BY n DESC;