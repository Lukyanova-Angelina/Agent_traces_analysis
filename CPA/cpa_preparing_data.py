#!/usr/bin/env python3
"""
CPA Шаг 2, часть 1: стратифицированная выборка из cpa_episodes.csv.

Страты:
  A. Топ-30 (tool_name, obj) — по 2
  B. Средние (10-100) — 40 случайных пар × 1
  C. Хвост (2-9) — 30 случайных пар × 1
  D. Длинные эпизоды (n_actions > 5) — 40 случайных
  E. С ошибками — 30 случайных

Выход: cpa_sample.csv (200) + cpa_sample_pilot.csv (25)
"""
import argparse
import pandas as pd


def stratify(df, seed=42):
    rng = df.sample(frac=1, random_state=seed)  # shuffle

    # A. Топ-30 пар
    top_pairs = df.groupby(["tool_name", "obj"]).size().sort_values(ascending=False).head(30)
    a_idx = []
    for pair in top_pairs.index:
        sub = df[(df["tool_name"] == pair[0]) & (df["obj"] == pair[1])]
        if len(sub) >= 2:
            a_idx.extend(sub.sample(2, random_state=seed).index.tolist())
    a = df.loc[a_idx].copy()
    a["stratum"] = "A_top_pairs"

    # B. Средние пары (10-100 эпизодов)
    pair_counts = df.groupby(["tool_name", "obj"]).size()
    mid_pairs = pair_counts[(pair_counts >= 10) & (pair_counts <= 100)]
    mid_sample = mid_pairs.sample(min(40, len(mid_pairs)), random_state=seed)
    b_idx = []
    for pair in mid_sample.index:
        sub = df[(df["tool_name"] == pair[0]) & (df["obj"] == pair[1])]
        b_idx.extend(sub.sample(1, random_state=seed).index.tolist())
    b = df.loc[b_idx].copy()
    b["stratum"] = "B_mid_pairs"

    # C. Хвост (2-9 эпизодов)
    tail_pairs = pair_counts[(pair_counts >= 2) & (pair_counts <= 9)]
    tail_sample = tail_pairs.sample(min(30, len(tail_pairs)), random_state=seed)
    c_idx = []
    for pair in tail_sample.index:
        sub = df[(df["tool_name"] == pair[0]) & (df["obj"] == pair[1])]
        c_idx.extend(sub.sample(1, random_state=seed).index.tolist())
    c = df.loc[c_idx].copy()
    c["stratum"] = "C_tail_pairs"

    # D. Длинные эпизоды (n_actions > 5)
    long_eps = df[df["n_actions"] > 5]
    d = long_eps.sample(min(40, len(long_eps)), random_state=seed).copy()
    d["stratum"] = "D_long_episodes"

    # E. С ошибками
    err_eps = df[df["statuses"].str.contains("error", na=False)]
    e = err_eps.sample(min(30, len(err_eps)), random_state=seed).copy()
    e["stratum"] = "E_with_errors"

    return pd.concat([a, b, c, d, e], ignore_index=True).drop_duplicates(subset=["chain_attempt_id", "episode_id"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="cpa_episodes.csv")
    ap.add_argument("--out", default="cpa_sample.csv")
    ap.add_argument("--pilot", default="cpa_sample_pilot.csv")
    ap.add_argument("--pilot-per-stratum", type=int, default=5)
    args = ap.parse_args()

    print(f"[load] {args.csv}")
    df = pd.read_csv(args.csv)
    print(f"[load] {len(df)} эпизодов")

    sample = stratify(df)
    print(f"[sample] {len(sample)} эпизодов после стратификации")
    print(f"\n=== По стратам ===")
    print(sample["stratum"].value_counts().to_string())

    sample.to_csv(args.out, index=False)
    print(f"[save] {args.out}")

    # Пилот — по N из каждой страты
    pilot = sample.groupby("stratum", group_keys=False).apply(
        lambda g: g.head(args.pilot_per_stratum)
    ).reset_index(drop=True)
    pilot.to_csv(args.pilot, index=False)
    print(f"[save] {args.pilot} ({len(pilot)} эпизодов)")

    # Что попадёт в пилот
    print(f"\n=== Пилот: распределение tool_name ===")
    print(pilot["tool_name"].value_counts().head(15).to_string())
    print(f"\n=== Пилот: harness ===")
    print(pilot["harness"].value_counts().to_string())


if __name__ == "__main__":
    main()