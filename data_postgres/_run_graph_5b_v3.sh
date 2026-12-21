#!/usr/bin/env bash
# Launcher графа v3 (фикс 9 мёртвых колонок в графовом слое).
# ТОТ ЖЕ parquet-источник и ТОТ ЖЕ чанкинг, что и для chain_features_v2;
# выход — НОВЫЙ файл chain_features_v3.csv (входные артефакты не трогаются).
# Роли (4 колонки X) патчатся ОТДЕЛЬНО postpatch_roles.py (streaming), как в v2:
# графовый --roles-from держит все actions в памяти (~19-20 ГБ → OOM).
set -u
REPO=/home/lina/Projects/PythonProjects/Agent_traces
cd "$REPO" || exit 2
export PYTHONPATH=/home/lina/.venvs/agent_traces_py312/lib/python3.12/site-packages
TL=/run/host/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2
LIBP=/run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu
PYPY=/run/host/usr/bin/python3.12
D=$REPO/data_postgres
OUT=$D/chain_features_v3.csv
AGG=$D/graph_5b_v3_report.txt
: > "$AGG"
rm -f "$OUT"
echo "DRIVER_START $(date -Is)" >> "$AGG"

specs=("c000 0 500" "c001 500 1000" "c002 1500 1000" "c003 2500 1000" \
       "c004 3500 1000" "c005 4500 1000" "c006 5500 1000" "c007 6500 1000" \
       "c008 7500 1000" "c009 8500 1000" "c010 9500 1000")
FAIL=0
for s in "${specs[@]}"; do
  set -- $s; NNN=$1; off=$2; lim=$3
  LOG=$D/graph_v3_${NNN}.log
  before=$(( $(wc -l < "$OUT" 2>/dev/null || echo 0) ))
  t0=$(date +%s.%N)
  "$TL" --library-path "$LIBP" "$PYPY" -u src/agent_traces/graphectory_pipeline.py \
    --actions-from  data_postgres/features_compact_all.parquet \
    --thoughts-from data_postgres/thoughts_v2_long.parquet \
    --metadata-from data_postgres/features_compact_all.parquet \
    --out data_postgres/chain_features_v3.csv \
    --skips-out "data_postgres/graph_skips_v3_${NNN}.csv" \
    --offset "$off" --limit-chains "$lim" --resume >> "$LOG" 2>&1
  EXIT=$?
  after=$(( $(wc -l < "$OUT" 2>/dev/null || echo 0) ))
  added=$(( after - before ))
  lastnf=$(tail -1 "$OUT" 2>/dev/null | awk -F',' '{print NF}')
  hdrnf=$(head -1 "$OUT" 2>/dev/null | awk -F',' '{print NF}')
  t1=$(date +%s.%N)
  dur=$(awk "BEGIN{printf \"%.1f\", $t1-$t0}")
  {
    echo "===== chunk ${NNN} offset=${off} limit=${lim} ====="
    echo "EXIT=$EXIT added=$added before=$before after=$after last_fields=$lastnf header_fields=$hdrnf dur_s=$dur"
  } >> "$AGG"
  if [ "$EXIT" != "0" ] || [ "$added" -le 0 ] || [ "$lastnf" != "$hdrnf" ]; then
    echo "STOP: FAIL at ${NNN} (EXIT=$EXIT added=$added last=$lastnf hdr=$hdrnf)" >> "$AGG"
    FAIL=1; break
  fi
done
echo "DRIVER_LOOP_DONE FAIL=$FAIL" >> "$AGG"

{
  echo "===== AGGREGATE ====="
  echo "total_lines=$(wc -l < "$OUT")"
  echo "unique_ids=$(tail -n +2 "$OUT" | awk -F',' '{print $1}' | sort -u | wc -l)"
  echo "dups=$(tail -n +2 "$OUT" | awk -F',' '{print $1}' | sort | uniq -d | wc -l)"
  echo "sum_written=$(grep -h -o 'written=[0-9]*' $D/graph_v3_c0*.log 2>/dev/null | cut -d= -f2 | awk '{s+=$1} END{print s+0}')"
  echo "sum_skipped=$(grep -h -o 'skipped=[0-9]*' $D/graph_v3_c0*.log 2>/dev/null | cut -d= -f2 | awk '{s+=$1} END{print s+0}')"
} >> "$AGG"
echo "DRIVER_DONE $(date -Is) FAIL=$FAIL" >> "$AGG"
