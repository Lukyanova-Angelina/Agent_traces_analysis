-- создаем новые категории действий
CREATE OR REPLACE VIEW NEW_v_action_categories AS
SELECT 
    chain_attempt_id,
    step_attempt_id,
    harness,
    action,
    action_status,
    CASE 
        WHEN action IN ('exec', 'bash', 'terminal', 'execute_code', 'run_command', 'run_script', 'process') THEN '1. Code & OS'
        WHEN action LIKE 'filesystem_%' OR action IN ('read', 'write', 'edit', 'patch', 'apply_patch', 'read_file', 'write_file', 'list_files', 'glob', 'grep', 'search_files', 'dir_list') THEN '2. File System'
        WHEN action LIKE 'excel_%' OR action LIKE 'docx_%' OR action = 'office_officecli' THEN '3. Office MCP'
        WHEN action IN ('task', 'todo', 'todowrite', 'update_plan', 'update_goal', 'sessions_spawn', 'sessions_yield', 'sessions_send', 'sessions_history', 'subagents', 'delegate_task', 'skill', 'skill_view', 'skill_manage', 'skills_list', 'verify_and_record', 'task_acceptance_review') THEN '4. Agent Meta'
        WHEN action LIKE 'browser_%' OR action LIKE 'web_%' OR action IN ('vision_analyze', 'image', 'ocr_pdf', 'view_image') THEN '5. Web & Vision'
        ELSE '6. Other/Unknown'
    END AS action_category
FROM v_agent_trace_actions;