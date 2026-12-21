#!/usr/bin/env python3
"""assemble_actions_chunked.py — сборка с низким потреблением RAM.
   Обрабатывает файлы порциями, пишет в parquet потоком через pyarrow.
"""
import argparse, csv, gzip, json, os, sys
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
csv.field_size_limit(sys.maxsize)

def _truthy(s):
    if pd.api.types.is_bool_dtype(s): return s.fillna(False)
    return s.astype(str).str.strip().str.lower().isin({"true","t","1","yes"})

def iter_rows(parts_dir, files):
    for fname in files:
        try:
            with gzip.open(os.path.join(parts_dir, fname), "rt", encoding="utf-8") as f:
                obj = json.loads(next(csv.reader(f))[0])
            a = obj.get("actions", [])
            if not isinstance(a, list): a = []
            yield {
                "chain_attempt_id": str(obj["chain_attempt_id"]),
                "actions_json": json.dumps(a, ensure_ascii=False, separators=(",", ":")),
                "n_actions": len(a),
                "has_actions": len(a) > 0,
            }
        except Exception as e:
            print(f"skip {fname}: {e}", file=sys.stderr)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts-dir", default="missing_parts")
    ap.add_argument("--meta", default="v_chain_attempts.csv")
    ap.add_argument("--out", default="features_compact.parquet")
    ap.add_argument("--chunk", type=int, default=2000)
    ap.add_argument("--skip-empty-actions", action="store_true")
    ap.add_argument("--drop-model", action="append", default=[])
    ap.add_argument("--drop-canary", action="store_true")
    ap.add_argument("--drop-invalid-scoring", action="store_true")
    args = ap.parse_args()

    files = sorted(f for f in os.listdir(args.parts_dir) if f.endswith(".jsonl.gz"))
    print(f"Файлов: {len(files)}", file=sys.stderr)

    print(f"Читаю {args.meta}...", file=sys.stderr)
    df_m = pd.read_csv(args.meta)
    df_m["chain_attempt_id"] = df_m["chain_attempt_id"].astype(str)

    writer = None
    total = 0
    for start in range(0, len(files), args.chunk):
        chunk_files = files[start:start + args.chunk]
        rows = list(iter_rows(args.parts_dir, chunk_files))
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df = df.merge(df_m, on="chain_attempt_id", how="left", suffixes=("", "_meta"))

        if args.skip_empty_actions:
            df = df[df["has_actions"]]
        if args.drop_model and "model_identifier" in df.columns:
            df = df[~df["model_identifier"].isin(args.drop_model)]
        if args.drop_canary and "is_canary" in df.columns:
            df = df[~_truthy(df["is_canary"])]
        if args.drop_invalid_scoring and "valid_for_scoring" in df.columns:
            df = df[_truthy(df["valid_for_scoring"])]

        if df.empty: continue

        table = pa.Table.from_pandas(df, preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(args.out, table.schema)
        writer.write_table(table)
        total += len(df)
        print(f"  chunk {start//args.chunk:02d}: {len(df)} rows (total {total})", file=sys.stderr)

    if writer:
        writer.close()
        print(f"Saved: {total} rows → {args.out}", file=sys.stderr)
    else:
        print("FATAL: no rows written", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
