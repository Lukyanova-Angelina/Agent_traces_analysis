#!/usr/bin/env bash
# Драйвер графа 5b: чанки c001..c010 (offset 500..9500, limit-chains 1000).
# Последовательно; на каждый чанк — превентивный RSS-монитор и STOP-on-FAIL.
# Код/защищённые артефакты не трогаются. --roles-from НЕ включается.
set -u
REPO=/home/lina/Projects/PythonProjects/Agent_traces
cd "$REPO" || exit 2
export PYTHONPATH=/home/lina/.venvs/agent_traces_py312/lib/python3.12/site-packages
TL=/run/host/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2
LIBP=/run/host/usr/lib/x86_64-linux-gnu:/run/host/lib/x86_64-linux-gnu
PYPY=/run/host/usr/bin/python3.12
D=$REPO/data_postgres
OUT=$D/chain_features_v2.csv
AGG=$D/graph_5b_chunks_1_10_report.txt
: > "$AGG"
echo "DRIVER_START $(date -Is)" >> "$AGG"

offsets=(500 1500 2500 3500 4500 5500 6500 7500 8500 9500)
i=1
FAIL=0
for off in "${offsets[@]}"; do
  NNN=$(printf 'c%03d' "$i")
  LOG=$D/graph_5b_${NNN}.log
  PIDF=$D/graph_5b_${NNN}.pid
  RSSF=$D/graph_5b_${NNN}.rss
  SKIPS=$D/graph_skips_v2_${NNN}.csv
  rm -f "$PIDF" "$RSSF" "$LOG"
  before=$(( $(wc -l < "$OUT" 2>/dev/null || echo 0) ))
  t_start=$(date +%s.%N)

  # превентивный монитор: ждёт появления pidfile, затем сэмплит RSS каждые 5с
  ( for _ in $(seq 1 600); do [ -s "$PIDF" ] && break; sleep 0.2; done
    PID=$(cat "$PIDF" 2>/dev/null)
    while [ -n "${PID:-}" ] && kill -0 "$PID" 2>/dev/null; do
      ps -o rss= -p "$PID" >> "$RSSF" 2>/dev/null
      sleep 5
    done ) &
  MON=$!

  # python: $! = PID именно python-процесса; EXIT дописывается после wait
  "$TL" --library-path "$LIBP" "$PYPY" -u src/agent_traces/graphectory_pipeline.py \
    --actions-from data_postgres/features_compact_all.parquet \
    --thoughts-from data_postgres/thoughts_v2_long.parquet \
    --metadata-from data_postgres/features_compact_all.parquet \
    --out data_postgres/chain_features_v2.csv \
    --skips-out "data_postgres/graph_skips_v2_${NNN}.csv" \
    --offset "$off" --limit-chains 1000 --resume \
    >> "$LOG" 2>&1 &
  PYPID=$!
  printf '%s\n' "$PYPID" > "$PIDF"
  wait "$PYPID"
  EXIT=$?
  echo "EXIT=$EXIT" >> "$LOG"
  wait "$MON" 2>/dev/null
  t_end=$(date +%s.%N)

  after=$(( $(wc -l < "$OUT" 2>/dev/null || echo 0) ))
  added=$(( after - before ))
  uniq=$(tail -n +2 "$OUT" | awk -F',' '{print $1}' | sort -u | wc -l)
  peak=$(sort -n "$RSSF" 2>/dev/null | tail -1); [ -z "${peak:-}" ] && peak=-1
  lastnf=$(tail -1 "$OUT" | awk -F',' '{print NF}')
  hdrnf=$(head -1 "$OUT" | awk -F',' '{print NF}')
  written=$(grep -o 'written=[0-9]*' "$LOG" 2>/dev/null | tail -1 | cut -d= -f2)
  skipped=$(grep -o 'skipped=[0-9]*' "$LOG" 2>/dev/null | tail -1 | cut -d= -f2)
  dur=$(awk "BEGIN{printf \"%.1f\", $t_end-$t_start}")
  if "$TL" --library-path "$LIBP" /run/host/usr/bin/dmesg 2>/dev/null | grep -qi -E 'oom|killed process|out of memory'; then OOM=YES; else OOM=no; fi

  {
    echo "===== chunk ${NNN} offset=${off} sleep_mon=5 ====="
    echo "EXIT=$EXIT written=${written:-?} skipped=${skipped:-?} added=$added before=$before after=$after"
    echo "unique_ids_total=$uniq last_fields=$lastnf header_fields=$hdrnf peak_rss_KiB=$peak dur_s=$dur dmesg_oom=$OOM"
  } >> "$AGG"

  if [ "$EXIT" != "0" ] || [ "$added" -le 0 ] || [ "$lastnf" != "$hdrnf" ] || [ "$OOM" = "YES" ]; then
    echo "STOP: FAIL at ${NNN} (EXIT=$EXIT added=$added last_fields=$lastnf header=$hdrnf oom=$OOM)" >> "$AGG"
    FAIL=1
    break
  fi
  i=$(( i + 1 ))
done
echo "DRIVER_LOOP_DONE FAIL=$FAIL" >> "$AGG"

# ─── агрегат ───
{
  echo "===== AGGREGATE ====="
  echo "total_lines=$(wc -l < "$OUT")"
  echo "unique_ids=$(tail -n +2 "$OUT" | awk -F',' '{print $1}' | sort -u | wc -l)"
  echo "dups=$(tail -n +2 "$OUT" | awk -F',' '{print $1}' | sort | uniq -d | wc -l)"
  echo "sum_written_all_chunks=$(grep -h -o 'written=[0-9]*' $D/graph_5b_c0*.log 2>/dev/null | cut -d= -f2 | awk '{s+=$1} END{print s+0}')"
  echo "sum_skipped_all_chunks=$(grep -h -o 'skipped=[0-9]*' $D/graph_5b_c0*.log 2>/dev/null | cut -d= -f2 | awk '{s+=$1} END{print s+0}')"
  echo "skips_csv_rows_total=$(cat $D/graph_skips_v2_c0*.csv 2>/dev/null | grep -vc '^chain_attempt_id')"
  echo "peak_rss_all_KiB=$(cat $D/graph_5b_c0*.rss 2>/dev/null | sort -n | tail -1)"
  echo "dmesg_oom_count_all=$("$TL" --library-path "$LIBP" /run/host/usr/bin/dmesg 2>/dev/null | grep -ci -E 'oom|killed process|out of memory')"
} >> "$AGG"

"$TL" --library-path "$LIBP" "$PYPY" - <<'PY' >> "$AGG" 2>&1
import pandas as pd
df = pd.read_csv('data_postgres/chain_features_v2.csv')
print("csv_rows", len(df), "csv_cols", df.shape[1])
print("csv_unique_ids", df['chain_attempt_id'].nunique(),
      "csv_dups", len(df) - df['chain_attempt_id'].nunique())
for c in ["n_results", "n_user_messages", "n_actions_without_result",
          "frac_actions_without_result"]:
    print(f"mean {c} = {df[c].mean():.4f}")
PY

echo "DRIVER_DONE $(date -Is) FAIL=$FAIL" >> "$AGG"
