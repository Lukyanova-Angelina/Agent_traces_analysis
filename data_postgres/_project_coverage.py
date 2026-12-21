#!/usr/bin/env python3
"""Проекция покрытия n_thoughts>0 после merge (read-only, шаг 9 pre-check)."""
import glob
import pyarrow.parquet as pq

BASE = "features_compact_with_thoughts_v1_tooltrace_only.parquet"
base = pq.read_table(BASE, columns=["chain_attempt_id"])
base_chains = list(base.column("chain_attempt_id").to_pylist())
baseset = set(base_chains)
print("base rows:", len(base_chains), "unique:", len(baseset))

covered = set()
for p in sorted(glob.glob("thoughts_v2_parts/part_*.parquet")):
    t = pq.read_table(p, columns=["chain_attempt_id"])
    ch = set(t.column("chain_attempt_id").to_pylist())
    print(f"  {p}: chains={len(ch)}  in base={len(ch & baseset)}")
    covered |= (ch & baseset)

print("covered chains (union ∩ base):", len(covered))
print("projected coverage n_thoughts>0: %.4f" % (len(covered) / len(baseset)))
print("v1 coverage was 0.467  (target ~0.689)")
