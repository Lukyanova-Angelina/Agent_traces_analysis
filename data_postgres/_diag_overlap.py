#!/usr/bin/env python3
"""Диагностика пересечения refetch-набора (read-only, ничего не пишет)."""
import pyarrow.parquet as pq

done = [l.strip() for l in open("thoughts_v2_done.txt") if l.strip()]
fail = [l.strip() for l in open("thoughts_v2_failed.txt") if l.strip()]
done_s, fail_s = set(done), set(fail)
first1050 = set(done[:1050])

good = set(pq.read_table(
    "thoughts_v2_parts/part_20261214_232958.parquet",
    columns=["chain_attempt_id"]).column("chain_attempt_id").to_pylist())

ref = set(l.strip() for l in open("refetch_ids.txt") if l.strip())

print("done lines        :", len(done), "unique", len(done_s))
print("fail lines        :", len(fail), "unique", len(fail_s))
print("first1050          :", len(first1050))
print("good chains        :", len(good))
print("refetch_ids        :", len(ref))
print()
print("first1050 & good   :", len(first1050 & good), "(expect 0)")
print("fail & good        :", len(fail_s & good))
print("fail & done        :", len(fail_s & done_s))
print("fail only (not done):", len(fail_s - done_s))
print("refetch & good     :", len(ref & good))
print()
missing_fails = fail_s - good
print("fails NOT in good  :", len(missing_fails))
proposed = first1050 | missing_fails
print("PROPOSED refetch (first1050 | fails-not-in-good):", len(proposed))
print("PROPOSED & good    :", len(proposed & good), "(should be 0)")
