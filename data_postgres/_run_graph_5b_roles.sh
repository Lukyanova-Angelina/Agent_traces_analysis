#!/usr/bin/env bash
# Launcher: финальный шаг — патч 4 колонок ролей в chain_features_v2.csv.
# $! = PID именно python; EXIT=$? дописывается в лог после wait.
set -u
cd /home/lina/Projects/PythonProjects/Agent_traces || exit 2
export PYTHONPATH=/home/lina/.venvs/agent_traces_py312/lib/python3.12/site-packages
D=/home/lina/Projects/PythonProjects/Agent_traces/data_postgres
LOG=$D/graph_5b_roles.log
PIDF=$D/graph_5b_roles.pid

/run/host/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 \
  --library-path /run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu \
  /run/host/usr/bin/python3.12 -u data_postgres/postpatch_roles.py \
  --chain-features data_postgres/chain_features_v2.csv \
  --roles-from data_postgres/roles_v2.parquet \
  --actions-from data_postgres/features_compact_all.parquet \
  --out data_postgres/chain_features_v2.csv \
  >> "$LOG" 2>&1 &
PY=$!
printf '%s\n' "$PY" > "$PIDF"
echo "PYTHON_PID=$PY" 
wait "$PY"
echo "EXIT=$?" >> "$LOG"
