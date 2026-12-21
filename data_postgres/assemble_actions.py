#!/usr/bin/env python3
"""assemble_actions.py — сборка features_compact.parquet.
   actions хранятся как JSON-строка (совместимо с pyarrow).
"""
import argparse, csv, gzip, json, os, sys
import pandas as pd
csv.field_size_limit(sys.maxsize)

def _truthy(s):
    if pd.api.types.is_bool_dtype(s): return s.fillna(False)
    return s.astype(str).str.strip().str.lower().isin({"true","t","1","yes"})

def load_actions(parts_dir):
    rows, bad, total = [], 0, 0
    for fname in sorted(os.listdir(parts_dir)):
        if not fname.endswith(".jsonl.gz"): continue
        total += 1
        try:
            with gzip.open(os.path.join(parts_dir, fname), "rt", encoding="utf-8") as f:
                obj = json.loads(next(csv.reader(f))[0])
            a = obj.get("actions", [])
            if not isinstance(a, list):
                a = []
            rows.append({
                "chain_attempt_id": str(obj["chain_attempt_id"]),
                "actions_json": json.dumps(a, ensure_ascii=False, separators=(",", ":")),
                "n_actions": len(a),
                "has_actions": len(a) > 0,
            })
        except Exception as e:
            bad += 1
            if bad <= 10: print(f"skip {fname}: {e}", file=sys.stderr)
    print(f"Actions: {len(rows)} ok, {bad} bad (из {total})", file=sys.stderr)
    return pd.DataFrame(rows)

def _load_small(path):
    if not path or not os.path.exists(path): return None
    if os.path.getsize(path) < 100:
        print(f"WARN: {path} пустой ({os.path.getsize(path)}b) — пропускаю", file=sys.stderr)
        return None
    try:
        df = pd.read_json(path, lines=True)
        if df.empty: return None
        if "chain_attempt_id" in df.columns:
            df["chain_attempt_id"] = df["chain_attempt_id"].astype(str)
        return df
    except Exception as e:
        print(f"WARN: {path}: {e}", file=sys.stderr); return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts-dir", default="missing_parts")
    ap.add_argument("--small", default="features_small.jsonl.gz")
    ap.add_argument("--meta", default="v_chain_attempts.csv")
    ap.add_argument("--out", default="features_compact.parquet")
    ap.add_argument("--skip-empty-actions", action="store_true")
    ap.add_argument("--drop-model", action="append", default=[])
    ap.add_argument("--drop-canary", action="store_true")
    ap.add_argument("--drop-invalid-scoring", action="store_true")
    args = ap.parse_args()

    df = load_actions(args.parts_dir)
    df_s = _load_small(args.small)
    if df_s is not None:
        df = df.merge(df_s, on="chain_attempt_id", how="left", suffixes=("","_small"))
        print(f"Merged small: {len(df_s)} rows", file=sys.stderr)

    print(f"Читаю {args.meta}...", file=sys.stderr)
    df_m = pd.read_csv(args.meta)
    if "chain_attempt_id" not in df_m.columns:
        print(f"FATAL: нет chain_attempt_id в {args.meta}: {list(df_m.columns)}", file=sys.stderr); sys.exit(1)
    df_m["chain_attempt_id"] = df_m["chain_attempt_id"].astype(str)
    df = df.merge(df_m, on="chain_attempt_id", how="left", suffixes=("","_meta"))
    print(f"Merged: {len(df)} rows", file=sys.stderr)

    if args.skip_empty_actions:
        n=len(df); df=df[df["has_actions"]]; print(f"  skip-empty: {n}→{len(df)}", file=sys.stderr)
    if args.drop_model and "model_identifier" in df.columns:
        n=len(df); df=df[~df["model_identifier"].isin(args.drop_model)]
        print(f"  drop-model {args.drop_model}: {n}→{len(df)}", file=sys.stderr)
    if args.drop_canary and "is_canary" in df.columns:
        n=len(df); df=df[~_truthy(df["is_canary"])]; print(f"  drop-canary: {n}→{len(df)}", file=sys.stderr)
    if args.drop_invalid_scoring and "valid_for_scoring" in df.columns:
        n=len(df); df=df[_truthy(df["valid_for_scoring"])]; print(f"  drop-invalid: {n}→{len(df)}", file=sys.stderr)

    df.to_parquet(args.out, index=False)
    print(f"Saved: {len(df)} rows → {args.out}", file=sys.stderr)

if __name__ == "__main__":
    main()
