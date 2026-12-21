#!/usr/bin/env python3
"""Точечная проверка наличия сэмплов good-part / first1050 в локальной БД."""
import pyarrow.parquet as pq

good = sorted(set(pq.read_table("thoughts_v2_parts/part_20261214_232958.parquet",
                                columns=["chain_attempt_id"])
                  .column("chain_attempt_id").to_pylist()))
done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
first1050 = sorted(set(done[:1050]))

sample = good[:10] + first1050[:10]
inlist = ",".join("'" + i + "'" for i in sample)
sql = (f"SELECT chain_attempt_id FROM v_agent_trace_full "
       f"WHERE chain_attempt_id IN ({inlist})\nGROUP BY chain_attempt_id ORDER BY 1;\n")
open("_probe3.sql", "w").write(sql)

# также запишем ожидаемые списки для сравнения
open("_probe3_good10.txt", "w").write("\n".join(good[:10]) + "\n")
open("_probe3_first10.txt", "w").write("\n".join(first1050[:10]) + "\n")
print("good[:10]=", good[:10])
print("first1050[:10]=", first1050[:10])
