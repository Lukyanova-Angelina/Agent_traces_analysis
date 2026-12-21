#!/usr/bin/env python3
"""Verify refetch-парта из remote CONN (шаг 2, read-only)."""
import pyarrow.parquet as pq

NEW  = "thoughts_v2_parts/part_20261216_002046.parquet"
GOOD = "thoughts_v2_parts/part_20261214_232958.parquet"

pf = pq.ParquetFile(NEW)
print("=== new part readable ===")
print("rows", pf.metadata.num_rows, "cols", pf.schema_arrow.names)

t = pq.read_table(NEW, columns=["chain_attempt_id"])
new_chains = set(t.column("chain_attempt_id").to_pylist())
print("unique chains in new part:", len(new_chains))

t = pq.read_table(NEW, columns=["n_thoughts"]) if False else None

good = set(pq.read_table(GOOD, columns=["chain_attempt_id"])
           .column("chain_attempt_id").to_pylist())
print("unique chains in good part:", len(good))

done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
first1050 = set(done[:1050])
print("first1050 (head -1050 thoughts_v2_done.txt):", len(first1050))

refetch = set(l.strip() for l in open("refetch_ids.txt") if l.strip())
fail = [l.strip() for l in open("refetch_failed.txt") if l.strip()]

print("first1050 & new-part :", len(first1050 & new_chains), "(expect ~723)")
print("refetch  & new-part  :", len(refetch & new_chains), "(expect ~1084)")
print("new-part & good-part :", len(new_chains & good), "(expect 0)")
print("refetch_failed.txt   :", len(fail), "ids (expect 0; STOP if >5)")
print("fail in first1050    :", len(set(fail) & first1050))
print("fail in refetch_ids  :", len(set(fail) & refetch))
print("fail ids:", fail)
