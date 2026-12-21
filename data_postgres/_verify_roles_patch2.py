#!/usr/bin/env python3
"""Доп. проверки: diff backup vs patched, объяснение mean n_results."""
from pathlib import Path

import pandas as pd

REPO = Path("/home/lina/Projects/PythonProjects/Agent_traces")
D = REPO / "data_postgres"
CSV = D / "chain_features_v2.csv"
BEFORE = D / "chain_features_v2.before_roles.csv"
ROLES = D / "roles_v2.parquet"

RESULT_COLS = ["n_results", "n_user_messages",
               "n_actions_without_result", "frac_actions_without_result"]

df = pd.read_csv(CSV, dtype={"chain_attempt_id": str})
bdf = pd.read_csv(BEFORE, dtype={"chain_attempt_id": str})
rdf = pd.read_parquet(ROLES)
rdf["chain_attempt_id"] = rdf["chain_attempt_id"].astype(str)

print("=== n_actions в итоговом CSV ===")
print(f"  mean n_actions = {df['n_actions'].mean():.3f}  "
      f"median={df['n_actions'].median()}  "
      f"mean n_results = {df['n_results'].mean():.3f}")

# diff: только 4 колонки могли измениться
b = bdf.set_index("chain_attempt_id").sort_index()
p = df.set_index("chain_attempt_id").sort_index()
common = b.index.intersection(p.index)
diff_cols = []
for c in b.columns:
    if c in RESULT_COLS:
        continue
    ne = (b.loc[common, c] != p.loc[common, c])
    # NaN-safe
    import numpy as np
    ne = ne & ~(b.loc[common, c].isna() & p.loc[common, c].isna())
    if ne.any():
        diff_cols.append((c, int(ne.sum())))
print()
print("=== Колонки (кроме 4 ролей), изменившиеся между backup и patched ===")
print("  ", diff_cols if diff_cols else "НЕТ — изменились только 4 колонки ролей")

print()
print("=== 9 цепочек, отсутствующих в roles_v2 (получают 0) ===")
ids = set(df["chain_attempt_id"])
missing = sorted(ids - set(rdf["chain_attempt_id"]))
print(f"  count={len(missing)}")
for m in missing:
    print("   ", m)

print()
print("=== вклад отсутствующих: их строки ===")
print(df[df["chain_attempt_id"].isin(missing)][
    ["chain_attempt_id", "n_actions", "n_results", "n_user_messages",
     "n_actions_without_result", "frac_actions_without_result"]].to_string(index=False))
