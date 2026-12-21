#!/usr/bin/env python3
"""Verify нового refetch-part (read-only)."""
import pyarrow.parquet as pq

NEW = "thoughts_v2_parts/part_20261216_000241.parquet"
GOOD = "thoughts_v2_parts/part_20261214_232958.parquet"

print("=== new part readable ===")
pf = pq.ParquetFile(NEW)
print("rows", pf.metadata.num_rows, "cols", pf.schema_arrow.names)

t = pq.read_table(NEW, columns=["chain_attempt_id"])
new_chains = set(t.column("chain_attempt_id").to_pylist())
print("unique chains in new part", len(new_chains))

done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
first1050 = set(done[:1050])
refetch = set(l.strip() for l in open("refetch_ids.txt") if l.strip())

good = set(pq.read_table(GOOD, columns=["chain_attempt_id"])
           .column("chain_attempt_id").to_pylist())

print("first1050 & new-part :", len(first1050 & new_chains), "(expect 1050)")
print("refetch  & new-part  :", len(refetch & new_chains), "(expect ~1084)")
print("new-part & good-part :", len(new_chains & good), "(expect 0)")

fail = [l.strip() for l in open("refetch_failed.txt") if l.strip()]
print("refetch_failed.txt lines:", len(fail), "(expect 0)")
