#!/usr/bin/env python3
"""Замер батчинга через COPY ... TO STDOUT (без \copy)."""
import subprocess, sys, time, os
import pyarrow.parquet as pq

CONN = os.environ["CONN"]

t = pq.read_table("features_compact_all.parquet", columns=["chain_attempt_id"])
ids = [i for i in t.column("chain_attempt_id").to_pylist() if i]
print(f"total chain ids: {len(ids)}", flush=True)

COPY = """COPY (
  SELECT row_to_json(t)::text
  FROM (
    SELECT chain_attempt_id, content::text AS content
    FROM v_agent_trace_full
    WHERE chain_attempt_id IN ({ids})
      AND event_type = 'output' AND stream_kind = 'tool_trace'
      AND length(trim(content::text)) > 2
  ) t
) TO STDOUT WITH (FORMAT CSV)"""

def run(ids_subset, timeout=300):
    ids_sql = ",".join(f"'{i}'" for i in ids_subset)
    sql = COPY.format(ids=ids_sql)
    st = time.time()
    p = subprocess.run(
        ["psql", CONN, "-q", "-v", "ON_ERROR_STOP=1",
         "-c", f"SET statement_timeout='{timeout}s'",
         "-c", sql],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    el = time.time() - st
    if p.returncode != 0:
        tail = (p.stderr.strip().splitlines() or [""])[-1][:200]
        return el, -1, tail
    rows = sum(1 for line in p.stdout.splitlines() if line.strip())
    return el, rows, ""

print(f"{'batch':>6} {'warm':>6} {'run1':>8} {'run2':>8} {'rows':>6} err")
for n in [1, 5, 10, 20, 50, 100, 200]:
    subset = ids[:n]
    run(subset)                       # warm
    e1, r1, err1 = run(subset)
    e2, r2, err2 = run(subset)
    rows = r2 if r2 >= 0 else r1
    print(f"{n:>6} {e1:>6.2f} {e1:>8.2f} {e2:>8.2f} {rows:>6} {err2[:60]}", flush=True)
