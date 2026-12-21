#!/usr/bin/env python3
"""Пересобрать refetch_ids.txt = first1050(done) ∪ (failed \\ good). Read-only к parts."""
import pyarrow.parquet as pq

done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
fail = set(l.strip() for l in open("thoughts_v2_failed.txt") if l.strip())
first1050 = set(done[:1050])

good = set(pq.read_table(
    "thoughts_v2_parts/part_20261214_232958.parquet",
    columns=["chain_attempt_id"]).column("chain_attempt_id").to_pylist())

ids = sorted(first1050 | (fail - good))
with open("refetch_ids.txt", "w") as f:
    f.write("\n".join(ids) + "\n")

print("written refetch_ids.txt:", len(ids))
print("intersection with good:", len(set(ids) & good), "(expect 0)")
print("first1050 covered:", len(set(ids) & first1050), "(expect 1050)")
print("fails-not-in-good covered:", len(set(ids) & (fail - good)), "(expect 34)")
