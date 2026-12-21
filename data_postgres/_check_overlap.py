#!/usr/bin/env python3
"""Санити: пересечение refetch_ids.txt с id good part (read-only)."""
import pyarrow.parquet as pq

ref = set(l.strip() for l in open("refetch_ids.txt") if l.strip())
t = pq.read_table("thoughts_v2_parts/part_20261214_232958.parquet",
                  columns=["chain_attempt_id"])
good = set(t.column("chain_attempt_id").to_pylist())
inter = ref & good
print("refetch ids:", len(ref))
print("good chains:", len(good))
print("intersection:", len(inter))
if inter:
    print("overlap sample:", list(inter)[:5])
