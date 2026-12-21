#!/usr/bin/env python3
"""Проверка числа цепочек features_compact_all и пересечения с local DB (read-only)."""
import pyarrow.parquet as pq

pf = pq.ParquetFile("features_compact_all.parquet")
print("features_compact_all rows (metadata):", pf.metadata.num_rows)
print("features_compact_all cols:", pf.schema_arrow.names)

t = pq.read_table("features_compact_all.parquet", columns=["chain_attempt_id"])
allc = set(t.column("chain_attempt_id").to_pylist())
print("features_compact_all unique chains:", len(allc))

good = set(pq.read_table("thoughts_v2_parts/part_20261214_232958.parquet",
                         columns=["chain_attempt_id"]).column("chain_attempt_id").to_pylist())
new = set(pq.read_table("thoughts_v2_parts/part_20261216_000241.parquet",
                        columns=["chain_attempt_id"]).column("chain_attempt_id").to_pylist())
print("good part chains:", len(good), " -> good subset of features_compact_all:",
      len(good - allc) == 0, "missing:", len(good - allc))
print("new part chains:", len(new), " -> subset:", len(new - allc) == 0, "missing:", len(new - allc))
