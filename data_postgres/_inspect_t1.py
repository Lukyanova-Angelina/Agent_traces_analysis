#!/usr/bin/env python3
"""Read-only inspection для шага 9 (merge wide). Ничего не меняет."""
import importlib.util
import pyarrow.parquet as pq

corrupt = "thoughts_v2_parts/part_20261214_230439.parquet"
good = "thoughts_v2_parts/part_20261214_232958.parquet"

print("=== corrupt part ===")
try:
    pf = pq.ParquetFile(corrupt)
    print("OK rows", pf.metadata.num_rows)
except Exception as e:
    print("READ FAIL:", type(e).__name__, str(e)[:300])

print("=== good part ===")
pf = pq.ParquetFile(good)
print("rows", pf.metadata.num_rows, "cols", pf.schema_arrow.names)
t = pq.read_table(good, columns=["chain_attempt_id"])
ch = set(t.column("chain_attempt_id").to_pylist())
print("unique chains", len(ch))

print("=== done/failed ===")
done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
fail = [l.strip() for l in open("thoughts_v2_failed.txt") if l.strip()]
print("done lines", len(done), "unique", len(set(done)))
print("fail lines", len(fail), "unique", len(set(fail)))
first1050 = set(done[:1050])
print("first1050 unique", len(first1050))
print("overlap first1050 & fail-unique", len(first1050 & set(fail)))
print("overlap first1050 & good-chains", len(first1050 & ch))

print("=== duckdb ===")
print("duckdb available:", importlib.util.find_spec("duckdb") is not None)
