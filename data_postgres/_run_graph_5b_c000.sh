#!/usr/bin/env bash
# Launcher: граф 5b, чанк 0 (offset 0, limit-chains 500).
# Запускает python в фоне ($! = PID именно python), пишет PID в .pid,
# ждёт завершения и дописывает EXIT=$? в лог.
cd /home/lina/Projects/PythonProjects/Agent_traces || exit 2
export PYTHONPATH=/home/lina/.venvs/agent_traces_py312/lib/python3.12/site-packages
LOG=/home/lina/Projects/PythonProjects/Agent_traces/data_postgres/graph_5b_c000.log
PIDFILE=/home/lina/Projects/PythonProjects/Agent_traces/data_postgres/graph_5b_c000.pid

/run/host/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 \
  --library-path /run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu \
  /run/host/usr/bin/python3.12 -u src/agent_traces/graphectory_pipeline.py \
  --actions-from data_postgres/features_compact_all.parquet \
  --thoughts-from data_postgres/thoughts_v2_long.parquet \
  --metadata-from data_postgres/features_compact_all.parquet \
  --out data_postgres/chain_features_v2.csv \
  --skips-out data_postgres/graph_skips_v2_c000.csv \
  --offset 0 --limit-chains 500 --resume \
  >> "$LOG" 2>&1 &
PY=$!
printf '%s\n' "$PY" > "$PIDFILE"
echo "PYTHON_PID=$PY"
wait "$PY"
echo "EXIT=$?" >> "$LOG"
