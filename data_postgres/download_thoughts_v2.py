#!/usr/bin/env python3
"""
download_thoughts_v2.py — выгрузка мыслей из v_agent_trace_full (фаза T1).

Отличие от download_thoughts.py (v1): значительно более широкий фильтр потоков.
v1 брал ТОЛЬКО ``event_type='output' AND stream_kind='tool_trace'`` и из-за этого
терял мысли openclaw/opencode (у GigaChat покрытие падало до 45.2%). v2 берёт:

* ``event_type='output'``                (tool_trace/native output — как v1);
* ``event_type='message' AND role='assistant'``                 (openclaw/GigaChat native);
* ``event_type='thinking'``              — ТОЛЬКО при флаге ``--include-thinking``
  (по умолчанию выключен: на chain ``000aef48`` thinking побуквенно дублирует финальный
  ``output``, это не CoT).

Находки T1b (chain ``000aef48``, opencode):
* ``opencode.message.completed`` УБРАН из фильтра: это сырой JSON-массив частей
  (``step-start``/``text``/...), а чистый текст той же реплики уже лежит в ``output``
  / ``native``; дедуп (по тексту) их не склеит → источник исключён целиком.
* Строки ``output`` с префиксом ``[Previous task context]`` — это промт задачи на
  ``event_order=0``, а не мысль модели → исключаются прямо в SQL (``NOT LIKE``).
* Строки-логи ``native`` вида ``timestamp=... level=INFO`` остаются в выгрузке, но
  признаются шумом при merge (префикс ``timestamp=``, см. ``merge_thoughts_v2.py``).

Дополнительные условия (как v1 + диагностика):
* ``content IS NOT NULL``;
* ``length(trim(content #>> '{}')) > 2``;
* ``content #>> '{}' NOT LIKE '[Previous task context]%'`` (промт задачи, не мысль);
* ``COALESCE(stream_kind,'') NOT IN ('stdout','stderr','stdoutstderr')``;
* текст извлекается ТОЛЬКО через ``content #>> '{}'`` (не ``::text``).

Дедуп: ``DISTINCT ON (chain_attempt_id, step_attempt_id, content_txt)`` с приоритетом
``stream_kind``: ``tool_trace > bridge > native > прочее``, затем ``event_type``:
``output > message > thinking``, затем ``event_order``, ``trace_stream_id``.

``model_failure`` НЕ фильтруется (может содержать полезную реплику модели).

Выгрузка батчами по ``--batch-size``; на таймауте батч рекурсивно делится пополам.
Resume через ``--done-file`` (туда пишутся только успешные батчи), ошибки — в
``--fail-file``. Результат — parquet-части в ``--out-dir`` (``part_*.parquet``),
которые потом сливает ``merge_thoughts_v2.py``.

Запуск (из каталога data_postgres, как v1):

    python download_thoughts_v2.py --conn "$CONN"
    python download_thoughts_v2.py --conn "$CONN" --limit 100 \
        --out-dir /tmp/thoughts_v2_smoke
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

csv.field_size_limit(sys.maxsize)

# Колонки вывода: как v1 (chain_attempt_id..tool_call_id) + event_type/stream_kind
# (последние две — для диагностики покрытия и для дедупа/merge).
SCHEMA = pa.schema([
    ("chain_attempt_id", pa.string()),
    ("step_attempt_id",  pa.string()),
    ("trace_stream_id",  pa.string()),
    ("event_order",      pa.int64()),
    ("content",          pa.string()),
    ("tool_call_id",     pa.string()),
    ("event_type",       pa.string()),
    ("stream_kind",      pa.string()),
])

# content #>> '{{}}' — извлекает строку из jsonb без кавычек. В Python-строке
# фигурные скобки пути '{}' экранируются как '{{}}' (иначе .format() упадёт).
# {ids} — список chain_attempt_id; {thinking} — опциональный OR-предикат.
COPY = """COPY (
  SELECT row_to_json(t)::text
  FROM (
    SELECT DISTINCT ON (chain_attempt_id, step_attempt_id, content_txt)
           chain_attempt_id,
           step_attempt_id,
           trace_stream_id,
           event_order,
           content_txt AS content,
           tool_call_id,
           event_type,
           stream_kind
    FROM (
      SELECT chain_attempt_id,
             step_attempt_id,
             trace_stream_id,
             event_order,
             content #>> '{{}}' AS content_txt,
             tool_call_id,
             event_type,
             stream_kind
      FROM v_agent_trace_full
      WHERE chain_attempt_id IN ({ids})
        AND (
              event_type = 'output'
              OR (event_type = 'message' AND role = 'assistant')
              {thinking}
            )
        AND content IS NOT NULL
        AND length(trim(content #>> '{{}}')) > 2
        -- T1b: "[Previous task context]" — промт задачи (event_order=0), не мысль модели
        AND content #>> '{{}}' NOT LIKE '[Previous task context]%'
        AND COALESCE(stream_kind, '') NOT IN ('stdout', 'stderr', 'stdoutstderr')
    ) src
    ORDER BY chain_attempt_id,
             step_attempt_id,
             content_txt,
             CASE stream_kind WHEN 'tool_trace' THEN 0
                              WHEN 'bridge'     THEN 1
                              WHEN 'native'     THEN 2
                              ELSE 3 END,
             CASE event_type WHEN 'output'   THEN 0
                             WHEN 'message'  THEN 1
                             WHEN 'thinking' THEN 2
                             ELSE 3 END,
             event_order,
             trace_stream_id
  ) t
) TO STDOUT WITH (FORMAT CSV)"""


def build_sql(ids, include_thinking):
    """Собирает SQL для одного батча (``ids`` — список chain_attempt_id)."""
    ids_sql = ",".join(f"'{i}'" for i in ids)
    thinking = "OR event_type = 'thinking'" if include_thinking else ""
    return COPY.format(ids=ids_sql, thinking=thinking)


def run_batch(conn, ids, timeout, include_thinking):
    sql = build_sql(ids, include_thinking)
    p = subprocess.run(
        ["psql", conn, "-q", "-v", "ON_ERROR_STOP=1",
         "-c", f"SET statement_timeout='{timeout}s'",
         "-c", sql],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        # Печатаем весь stderr (а не последнюю строку) — важно для диагностики.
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


def download_batch(conn, ids, timeout, include_thinking, fail_list):
    try:
        return run_batch(conn, ids, timeout, include_thinking)
    except RuntimeError as e:
        msg = str(e).lower()
        if (any(k in msg for k in ("timeout", "canceling", "ssl", "connection", "eof"))
                and len(ids) > 1):
            mid = len(ids) // 2
            return (download_batch(conn, ids[:mid], timeout, include_thinking, fail_list) +
                    download_batch(conn, ids[mid:], timeout, include_thinking, fail_list))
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
    ap = argparse.ArgumentParser(description="Выгрузка мыслей v2 (широкий фильтр потоков).")
    ap.add_argument("--conn", default=os.environ.get("CONN", ""))
    ap.add_argument("--in-parquet", default="features_compact_all.parquet",
                    help="parquet со списком chain_attempt_id (как v1)")
    ap.add_argument("--ids-file", default=None,
                    help="текстовый файл со списком id (приоритет над --in-parquet)")
    ap.add_argument("--out-dir", default="thoughts_v2_parts",
                    help="каталог для part_*.parquet")
    ap.add_argument("--done-file", default="thoughts_v2_done.txt",
                    help="resume: успешно выгруженные chain_attempt_id")
    ap.add_argument("--fail-file", default="thoughts_v2_failed.txt",
                    help="сюда пишутся id полностью упавших батчей")
    ap.add_argument("--include-thinking", action="store_true",
                    help="включить event_type='thinking' (по умолчанию ВЫКЛ)")
    ap.add_argument("--batch-size", type=int, default=50)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--chunk-rows", type=int, default=5000,
                    help="флаш буфера в parquet при достижении N строк")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--log-every", type=int, default=5)
    args = ap.parse_args()

    if not args.conn:
        print("FATAL: CONN пустой", file=sys.stderr)
        sys.exit(1)
    if subprocess.run(["psql", args.conn, "-c", "SELECT 1"],
                      capture_output=True).returncode != 0:
        print("FATAL: SELECT 1 упал", file=sys.stderr)
        sys.exit(1)

    # ─── список chain_attempt_id ───
    if args.ids_file:
        ids = [l.strip() for l in Path(args.ids_file).read_text().splitlines() if l.strip()]
    else:
        t = pq.read_table(args.in_parquet, columns=["chain_attempt_id"])
        ids = [i for i in t.column("chain_attempt_id").to_pylist() if i]
    print(f"input ids: {len(ids)}", flush=True)

    # ─── resume ───
    done = set()
    if Path(args.done_file).exists():
        done = set(Path(args.done_file).read_text().splitlines())
    todo = [i for i in ids if i not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"already done: {len(done)}  todo: {len(todo)} "
          f"include_thinking={args.include_thinking}", flush=True)

    # ─── выход: отдельная part-часть на запуск (не затирает прошлые) ───
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    part_path = out_dir / f"part_{time.strftime('%Y%m%d_%H%M%S')}.parquet"

    writer = pq.ParquetWriter(part_path, SCHEMA, compression="zstd")
    done_f = open(args.done_file, "a")
    fail_f = open(args.fail_file, "a")
    fail_list = []
    buf = []
    t0 = time.time()
    n_batches = (len(todo) + args.batch_size - 1) // args.batch_size
    ok_batches = 0

    try:
        for bi in range(n_batches):
            batch = todo[bi * args.batch_size:(bi + 1) * args.batch_size]
            fail_list.clear()
            rows = download_batch(args.conn, batch, args.timeout,
                                  args.include_thinking, fail_list)
            buf.extend(rows)
            if len(buf) >= args.chunk_rows:
                flush(writer, buf)

            failed_set = set(fail_list)
            if not failed_set:
                for cid in batch:  # батч успешен — все ID в done
                    done_f.write(cid + "\n")
                ok_batches += 1
            else:
                for cid in failed_set:  # батч упал — только id в fail, не в done
                    fail_f.write(cid + "\n")
            done_f.flush()
            fail_f.flush()

            if (bi + 1) % args.log_every == 0 or bi + 1 == n_batches:
                el = time.time() - t0
                rate = (bi + 1) / el if el > 0 else 0
                eta = (n_batches - bi - 1) / rate if rate > 0 else 0
                print(f"[{bi + 1}/{n_batches}] ok_batches={ok_batches} "
                      f"rows_buf={len(buf)} elapsed={el:.1f}s "
                      f"rate={rate:.2f}b/s eta={eta:.0f}s", flush=True)
    finally:
        flush(writer, buf)
        writer.close()
        done_f.close()
        fail_f.close()

    print(f"DONE. out={part_path}  elapsed={time.time() - t0:.1f}s", flush=True)
    if Path(args.fail_file).exists() and Path(args.fail_file).stat().st_size > 0:
        print(f"WARN: failed chain ids in {args.fail_file}", flush=True)


if __name__ == "__main__":
    main()

