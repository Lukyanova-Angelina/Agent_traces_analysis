#!/usr/bin/env python3
"""Сколько из 1084 refetch-id реально есть в локальной v_agent_trace_full."""
import pyarrow.parquet as pq

ref = sorted(set(l.strip() for l in open("refetch_ids.txt") if l.strip()))
done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
first1050 = sorted(set(done[:1050]))
inlist = ",".join("'" + i + "'" for i in ref)
sql = ("SELECT count(DISTINCT chain_attempt_id) AS refetch_present "
       f"FROM v_agent_trace_full WHERE chain_attempt_id IN ({inlist});\n"
       "SELECT count(DISTINCT chain_attempt_id) AS first1050_present "
       f"FROM v_agent_trace_full WHERE chain_attempt_id IN "
       f"({','.join(chr(39)+i+chr(39) for i in first1050)});\n")
open("_probe4.sql", "w").write(sql)
print("refetch ids:", len(ref), " first1050:", len(first1050))
