#!/usr/bin/env python3
import argparse, csv, json, os, subprocess, sys, time
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq

csv.field_size_limit(sys.maxsize)

SCHEMA = pa.schema([
    ("chain_attempt_id", pa.string()),
    ("step_attempt_id",  pa.string()),
    ("trace_stream_id",  pa.string()),
    ("event_order",      pa.int64()),
    ("content",          pa.string()),
    ("tool_call_id",     pa.string()),
])

# content #>> '{{}}' — извлекает строку из jsonb без кавычек
COPY = """COPY (
  SELECT row_to_json(t)::text
  FROM (
    SELECT chain_attempt_id,
           step_attempt_id,
           trace_stream_id,
           event_order,
           content #>> '{{}}' AS content,
           tool_call_id
    FROM v_agent_trace_full
    WHERE chain_attempt_id IN ({ids})
      AND event_type = 'output'
      AND stream_kind = 'tool_trace'
      AND content IS NOT NULL
      AND length(trim(content #>> '{{}}')) > 2
    ORDER BY chain_attempt_id, trace_stream_id, event_order
  ) t
) TO STDOUT WITH (FORMAT CSV)"""

def run_batch(conn, ids, timeout):
    ids_sql = ",".join(f"'{i}'" for i in ids)
    sql = COPY.format(ids=ids_sql)
    p = subprocess.run(
        ["psql", conn, "-q", "-v", "ON_ERROR_STOP=1",
         "-c", f"SET statement_timeout='{timeout}s'",
         "-c", sql],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        # ПЕЧАТАЕМ ВЕСЬ stderr, а не последнюю строку
        raise RuntimeError(p.stderr.strip()[:1000])
    rows = []
    for row in csv.reader(p.stdout.splitlines()):
        if not row or not row[0].strip():
            continue
        try:
            obj = json.loads(row[0])
        except json.JSONDecodeError:
            continue
        rows.append(obj)
    return rows

def download_batch(conn, ids, timeout, fail_list):
    try:
        return run_batch(conn, ids, timeout)
    except RuntimeError as e:
        msg = str(e).lower()
        if ("timeout" in msg or "canceling" in msg) and len(ids) > 1:
            mid = len(ids) // 2
            return (download_batch(conn, ids[:mid], timeout, fail_list) +
                    download_batch(conn, ids[mid:], timeout, fail_list))
        print(f"  ! FAIL batch ({len(ids)} ids): {e}", flush=True)
        fail_list.extend(ids)
        return []

def flush(writer, buf):
    if not buf:
        return
    tbl = pa.Table.from_pylist(buf, schema=SCHEMA)
    writer.write_table(tbl)
    buf.clear()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--conn", default=os.environ.get("CONN", ""))
    ap.add_argument("--in-parquet", default="features_compact_all.parquet")
    ap.add_argument("--out", default="features_thoughts.parquet")
    ap.add_argument("--done-file", default="thoughts_done.txt")
    ap.add_argument("--fail-file", default="thoughts_failed.txt")
    ap.add_argument("--ids-file", default=None)
    ap.add_argument("--batch-size", type=int, default=50)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--chunk-rows", type=int, default=5000)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--log-every", type=int, default=5)
    args = ap.parse_args()

    if not args.conn:
        print("FATAL: CONN пустой", file=sys.stderr); sys.exit(1)
    if subprocess.run(["psql", args.conn, "-c", "SELECT 1"],
                      capture_output=True).returncode != 0:
        print("FATAL: SELECT 1 упал", file=sys.stderr); sys.exit(1)

    if args.ids_file:
        ids = [l.strip() for l in Path(args.ids_file).read_text().splitlines() if l.strip()]
    else:
        t = pq.read_table(args.in_parquet, columns=["chain_attempt_id"])
        ids = [i for i in t.column("chain_attempt_id").to_pylist() if i]
    print(f"input ids: {len(ids)}", flush=True)

    done = set()
    if Path(args.done_file).exists():
        done = set(Path(args.done_file).read_text().splitlines())
    todo = [i for i in ids if i not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"already done: {len(done)}  todo: {len(todo)}", flush=True)

    writer = pq.ParquetWriter(args.out, SCHEMA, compression="zstd")
    done_f = open(args.done_file, "a")
    fail_f = open(args.fail_file, "a")
    fail_list = []
    buf = []
    t0 = time.time()
    n_batches = (len(todo) + args.batch_size - 1) // args.batch_size
    ok_batches = 0

    try:
        for bi in range(n_batches):
            batch = todo[bi*args.batch_size : (bi+1)*args.batch_size]
            fail_list.clear()
            rows = download_batch(args.conn, batch, args.timeout, fail_list)
            buf.extend(rows)
            if len(buf) >= args.chunk_rows:
                flush(writer, buf)

            failed_set = set(fail_list)
            if not failed_set:
                # batch успешен — все ID в done
                for cid in batch:
                    done_f.write(cid + "\n")
                ok_batches += 1
            else:
                # batch частично/полностью упал — НЕ пишем в done
                for cid in failed_set:
                    fail_f.write(cid + "\n")
            done_f.flush()
            fail_f.flush()

            if (bi+1) % args.log_every == 0 or bi+1 == n_batches:
                el = time.time() - t0
                rate = (bi+1) / el if el > 0 else 0
                eta = (n_batches - bi - 1) / rate if rate > 0 else 0
                print(f"[{bi+1}/{n_batches}] ok_batches={ok_batches} "
                      f"rows_buf={len(buf)} elapsed={el:.1f}s "
                      f"rate={rate:.2f}b/s eta={eta:.0f}s", flush=True)
    finally:
        flush(writer, buf)
        writer.close()
        done_f.close()
        fail_f.close()

    print(f"DONE. out={args.out}  elapsed={time.time()-t0:.1f}s", flush=True)
    if Path(args.fail_file).exists() and Path(args.fail_file).stat().st_size > 0:
        print(f"WARN: failed chain ids in {args.fail_file}", flush=True)

if __name__ == "__main__":
    main()
