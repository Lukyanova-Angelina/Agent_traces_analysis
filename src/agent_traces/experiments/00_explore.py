"""Разведка данных: распределения классов и статусов. Вывод пишется в run_output/explore.txt."""
import os
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()
OUT = Path(__file__).parent / "run_output" / "explore.txt"
engine = create_engine(os.environ["ATA_DB_URL"])

QUERIES = {
    "chains by harness x valid x canary": """
        SELECT harness, valid_for_scoring, is_canary, count(*) AS n
        FROM v_chain_attempts GROUP BY 1,2,3 ORDER BY 1,2,3""",
    "model_identifier (valid, non-canary)": """
        SELECT model_identifier, harness, count(*) AS n
        FROM v_chain_attempts WHERE valid_for_scoring IS TRUE AND is_canary IS FALSE
        GROUP BY 1,2 ORDER BY n DESC""",
    "status": """
        SELECT status, count(*) AS n FROM v_chain_attempts GROUP BY 1 ORDER BY n DESC""",
    "dataset_family x dataset_task_id count": """
        SELECT dataset_family, count(DISTINCT dataset_task_id) AS tasks, count(*) AS chains
        FROM v_chain_attempts GROUP BY 1""",
    "actions: action_status": """
        SELECT action_status, count(*) AS n FROM v_agent_trace_actions GROUP BY 1 ORDER BY n DESC LIMIT 30""",
    "actions: action_source": """
        SELECT action_source, count(*) AS n FROM v_agent_trace_actions GROUP BY 1 ORDER BY n DESC""",
    "new_v_action_categories: category": """
        SELECT action_category, count(*) AS n FROM new_v_action_categories GROUP BY 1 ORDER BY n DESC""",
    "full: stream_kind x role": """
        SELECT stream_kind, role, count(*) AS n FROM v_agent_trace_full GROUP BY 1,2 ORDER BY n DESC""",
    "actions dup check (chain, step, tool_call, block)": """
        SELECT count(*) AS rows_total,
               count(DISTINCT (chain_attempt_id, step_attempt_id, tool_call_id, action_block_index)) AS uniq
        FROM v_agent_trace_actions WHERE tool_call_id IS NOT NULL""",
}

with engine.connect() as conn, OUT.open("w", encoding="utf-8") as f:
    for title, q in QUERIES.items():
        f.write(f"\n=== {title} ===\n")
        f.write(pd.read_sql(text(q), conn).to_string(index=False) + "\n")
print("done", OUT)
