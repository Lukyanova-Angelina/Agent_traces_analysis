#!/usr/bin/env python3
"""Генерит SQL для проверки: сколько цепочек good-part / first1050 есть в локальной БД."""
import pyarrow.parquet as pq

good = sorted(set(pq.read_table(
    "thoughts_v2_parts/part_20261214_232958.parquet",
    columns=["chain_attempt_id"]).column("chain_attempt_id").to_pylist()))
done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
first1050 = sorted(set(done[:1050]))

good_sample = good[:300]  # первые 300 good-цепочек


def inlist(ids):
    return ",".join("'" + i + "'" for i in ids)


sql = (
    "SET statement_timeout='300s';\n"
    "SELECT 'good_300_total' AS probe, count(DISTINCT chain_attempt_id) AS n\n"
    f"  FROM v_agent_trace_full WHERE chain_attempt_id IN ({inlist(good_sample)});\n"
    "SELECT 'first1050_total' AS probe, count(DISTINCT chain_attempt_id) AS n\n"
    f"  FROM v_agent_trace_full WHERE chain_attempt_id IN ({inlist(first1050)});\n"
)
open("_db_probe.sql", "w").write(sql)
print("wrote _db_probe.sql; good chains:", len(good), "sample:", len(good_sample),
      "first1050:", len(first1050))
