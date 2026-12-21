#!/usr/bin/env python3
"""Независимая верификация патча ролей в chain_features_v2.csv (read-only)."""
import json
from pathlib import Path

import pandas as pd

REPO = Path("/home/lina/Projects/PythonProjects/Agent_traces")
D = REPO / "data_postgres"
CSV = D / "chain_features_v2.csv"
BEFORE = D / "chain_features_v2.before_roles.csv"
ROLES = D / "roles_v2.parquet"

RESULT_COLS = ["n_results", "n_user_messages",
               "n_actions_without_result", "frac_actions_without_result"]


def raw_integrity(path):
    with open(path, "rb") as f:
        data = f.read()
    lines = data.split(b"\n")
    ends_nl = data.endswith(b"\n")
    # убрать хвостовой пустой элемент, если файл кончается переводом строки
    body = lines[:-1] if ends_nl else lines
    header = body[0].decode("utf-8")
    hfields = len(header.split(","))
    last = body[-1].decode("utf-8")
    lfields = len(last.split(","))
    return {
        "lines": len(body),
        "ends_with_newline": ends_nl,
        "header_fields": hfields,
        "last_fields": lfields,
        "last_first_col": last.split(",")[0],
        "last_line_120": last[:120],
    }


def main():
    print("=" * 70)
    print("RAW INTEGRITY  chain_features_v2.csv")
    print("=" * 70)
    ri = raw_integrity(CSV)
    for k, v in ri.items():
        print(f"  {k}: {v}")

    df = pd.read_csv(CSV, dtype={"chain_attempt_id": str})
    print()
    print("=" * 70)
    print("PANDAS  chain_features_v2.csv")
    print("=" * 70)
    print(f"  rows={len(df)}  cols={df.shape[1]}")
    print(f"  unique chain_attempt_id={df['chain_attempt_id'].nunique()}")
    print(f"  duplicated ids={int(df['chain_attempt_id'].duplicated().sum())}")
    print()
    print("  -- 4 колонки ролей (факт из CSV) --")
    for c in RESULT_COLS:
        print(f"  mean {c} = {df[c].mean():.6f}   sum={df[c].sum():.2f}")

    # ---- независимый пересчёт из roles_v2 (по нашим 7542 chain ids) ----
    rdf = pd.read_parquet(ROLES)
    print()
    print("=" * 70)
    print("roles_v2.parquet  (source)")
    print("=" * 70)
    print(f"  chains={len(rdf)}  cols={list(rdf.columns)}")
    rdf["chain_attempt_id"] = rdf["chain_attempt_id"].astype(str)
    print(f"  sum(n_results) ALL={int(rdf['n_results'].sum())}  "
          f"mean={rdf['n_results'].mean():.6f}")
    print(f"  sum(n_user_messages) ALL={int(rdf['n_user_messages'].sum())}  "
          f"mean={rdf['n_user_messages'].mean():.6f}")

    ids = set(df["chain_attempt_id"].tolist())
    sub = rdf[rdf["chain_attempt_id"].isin(ids)]
    print()
    print(f"  наши chain ids, найденных в roles_v2: {len(sub)} / {len(ids)}")
    print(f"  sum(n_results) SUBSET={int(sub['n_results'].sum())}  "
          f"mean={sub['n_results'].mean():.6f}")
    print(f"  sum(n_user_messages) SUBSET={int(sub['n_user_messages'].sum())}  "
          f"mean={sub['n_user_messages'].mean():.6f}")

    # ---- frac two ways ----
    mean_frac = df["frac_actions_without_result"].mean()
    mean_nores = df["n_actions_without_result"].mean()
    ratio = df["n_actions_without_result"].sum() / df["n_actions"].clip(lower=1).sum()
    print()
    print("=" * 70)
    print("frac_actions_without_result — две метрики")
    print("=" * 70)
    print(f"  mean(frac_actions_without_result) = {mean_frac:.6f}")
    print(f"  mean(n_actions_without_result)    = {mean_nores:.6f}")
    print(f"  sum(n_nores)/sum(n_actions)       = {ratio:.6f}")

    # ---- сравнение с бэкапом ----
    if BEFORE.exists():
        bdf = pd.read_csv(BEFORE, dtype={"chain_attempt_id": str})
        print()
        print("=" * 70)
        print("BACKUP  chain_features_v2.before_roles.csv (до патча)")
        print("=" * 70)
        print(f"  rows={len(bdf)}  cols={bdf.shape[1]}")
        for c in RESULT_COLS:
            print(f"  mean {c} = {bdf[c].mean():.6f}")
        same_ids = set(bdf['chain_attempt_id']) == ids
        print(f"  те же chain ids: {same_ids}")


if __name__ == "__main__":
    main()
