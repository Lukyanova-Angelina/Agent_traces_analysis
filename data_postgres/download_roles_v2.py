#!/usr/bin/env python3
"""
download_roles_v2.py — выгрузка АГРЕГАТОВ РОЛЕЙ из v_agent_trace_full (фаза 5b-fix).

Зачем. В parquet-режиме граф (`graphectory_pipeline.py`) получает ``full_rows``
ТОЛЬКО из thoughts-parquet (`download_thoughts_v2.py`), где нет строк
``role='tool'`` / ``role='user'``. Из-за этого 4 признака X вырождаются в
константы (задача 5b-fix):

* ``n_results``                 (baseline mean **27.70**) → 0;
* ``n_user_messages``           (baseline mean **1.568**) → 0;
* ``n_actions_without_result``  → = ``n_actions``;
* ``frac_actions_without_result`` → **1.0** (инвертированный смысл; baseline 0.029).

Этот скрипт выгружает ТОЛЬКО агрегаты (без ``content``) и позволяет
восстановить эти 4 колонки (см. ``src/agent_traces/roles_patch.py``).

Источник — **УДАЛЁННАЯ** БД ``pg-ata.humaneconomy.ru`` (13 730 «новых» цепочек
есть только там; локальная ``ata_logs_import`` — старый снимок). Список цепочек
берётся из ``features_compact_all.parquet`` (17 857), а НЕ из локального
``v_chain_attempts.csv``.

SQL (агрегаты по цепочке):

    n_results            = count(*) FILTER (WHERE role = 'tool')
    n_user_messages      = count(*) FILTER (WHERE role = 'user')
    result_tool_call_ids = array_agg(DISTINCT tool_call_id) FILTER (WHERE role = 'tool')

Схема выхода (:data:`SCHEMA`): ``chain_attempt_id`` (string), ``n_results``
(int64), ``n_user_messages`` (int64), ``result_tool_call_ids`` (list<string>).

``action_tool_call_ids`` НЕ выгружается: разведка показала, что ``tool_call_id``
есть внутри ``actions_json`` (``features_compact_all.parquet``), поэтому anti-join
``n_actions_without_result`` делается локально (см. ``roles_patch.py``).

Запуск (из каталога ``data_postgres``; для TLS нужен ``pg-ata-ca.pem``):

    export CONN_ROLES="host=pg-ata.humaneconomy.ru port=443 dbname=ata_logs \
user=ata_external_read sslmode=verify-full sslrootcert=./pg-ata-ca.pem"
    PGPASSWORD=... python download_roles_v2.py --conn "$CONN_ROLES"

Смоук (безопасно, в /tmp, 100 цепочек):

    PGPASSWORD=... python download_roles_v2.py --conn "$CONN_ROLES" --limit 100 \
        --out /tmp/roles_v2_smoke.parquet --done-file /tmp/roles_v2_smoke_done.txt \
        --fail-file /tmp/roles_v2_smoke_failed.txt

Выгрузка батчами по ``--batch-size`` (default 500); на таймауте батч рекурсивно
делится пополам. Resume — через ``--done-file`` (туда пишутся только успешные
батчи); упавшие id — в ``--fail-file``. Результат — один parquet ``--out``
(агрегаты малы: ≤ 17 857 строк), который при resume дополняется ранее
выгруженными строками.

Проверка схемы удалённой БД (Задача 0.1) — до первого запуска:

    psql "$CONN_ROLES" -v ON_ERROR_STOP=1 -c "SET statement_timeout='180s'" -c "
    SELECT column_name, data_type FROM information_schema.columns
    WHERE table_name = 'v_agent_trace_full'
      AND column_name IN ('chain_attempt_id','role','tool_call_id','stream_kind',
                          'event_type','event_order','step_attempt_id')
    ORDER BY column_name;"

Если ``role``/``tool_call_id`` переименованы или отсутствуют — СТОП, поправить
SQL ниже под реальную схему.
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

# Дефолт — удалённая БД (параметры из data_postgres/README.txt). Пароль
# НЕ хранится: задайте PGPASSWORD / .pgpass или передайте --conn целиком.
DEFAULT_CONN = ("host=pg-ata.humaneconomy.ru port=443 dbname=ata_logs "
                "user=ata_external_read sslmode=verify-full "
                "sslrootcert=./pg-ata-ca.pem")

SCHEMA = pa.schema([
    ("chain_attempt_id",     pa.string()),
    ("n_results",            pa.int64()),
    ("n_user_messages",      pa.int64()),
    ("result_tool_call_ids", pa.list_(pa.string())),
])

# {ids} — список chain_attempt_id. row_to_json → одна CSV-строка на цепочку.
COPY = """COPY (
  SELECT row_to_json(t)::text
  FROM (
    SELECT chain_attempt_id,
           count(*) FILTER (WHERE role = 'tool') AS n_results,
           count(*) FILTER (WHERE role = 'user') AS n_user_messages,
           array_agg(DISTINCT tool_call_id)
             FILTER (WHERE role = 'tool') AS result_tool_call_ids
    FROM v_agent_trace_full
    WHERE chain_attempt_id IN ({ids})
    GROUP BY chain_attempt_id
  ) t
) TO STDOUT WITH (FORMAT CSV)"""


def build_sql(ids):
    """Собирает SQL для одного батча (``ids`` — список chain_attempt_id)."""
    ids_sql = ",".join(f"'{i}'" for i in ids)
    return COPY.format(ids=ids_sql)


def run_batch(conn, ids, timeout):
    sql = build_sql(ids)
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


def download_batch(conn, ids, timeout, fail_list):
    """Батч; на таймауте делится пополам; полностью упавшие id — в fail_list."""
    try:
        return run_batch(conn, ids, timeout)
    except RuntimeError as e:
        msg = str(e).lower()
        if (any(k in msg for k in ("timeout", "canceling", "ssl", "connection", "eof"))
                and len(ids) > 1):
            mid = len(ids) // 2
            return (download_batch(conn, ids[:mid], timeout, fail_list) +
                    download_batch(conn, ids[mid:], timeout, fail_list))
        print(f"  ! FAIL batch ({len(ids)} ids): {e}", flush=True)
        fail_list.extend(ids)
        return []


def _normalize(obj):
    """JSON-строка → dict со схемой :data:`SCHEMA` (None-safe)."""
    cid = obj.get("chain_attempt_id")
    if cid is None:
        return None
    ids = obj.get("result_tool_call_ids") or []
    if not isinstance(ids, list):
        ids = []
    ids = [str(x) for x in ids if x is not None]
    return {
        "chain_attempt_id": str(cid),
        "n_results": int(obj.get("n_results") or 0),
        "n_user_messages": int(obj.get("n_user_messages") or 0),
        "result_tool_call_ids": ids,
    }


def load_existing(path):
    """Ранее выгруженные строки (resume) → {chain: row}."""
    if not Path(path).exists():
        return {}
    t = pq.read_table(path)
    return {str(r["chain_attempt_id"]): r for r in t.to_pylist()}


def write_out(path, by_chain):
    rows = [by_chain[c] for c in sorted(by_chain)]
    tbl = pa.Table.from_pylist(rows, schema=SCHEMA)
    pq.write_table(tbl, path, compression="zstd")


def main():
    ap = argparse.ArgumentParser(
        description="Выгрузка агрегатов ролей (n_results/n_user_messages/"
                    "result_tool_call_ids) из удалённой БД.")
    ap.add_argument("--conn", default=os.environ.get("CONN", "") or DEFAULT_CONN,
                    help="строка подключения psql (default — удалённая БД; "
                         "пароль через PGPASSWORD)")
    ap.add_argument("--in-parquet", default="features_compact_all.parquet",
                    help="parquet со списком chain_attempt_id (17 857)")
    ap.add_argument("--ids-file", default=None,
                    help="текстовый файл со списком id (приоритет над --in-parquet)")
    ap.add_argument("--out", default="roles_v2.parquet",
                    help="выходной parquet (агрегаты)")
    ap.add_argument("--done-file", default="roles_v2_done.txt",
                    help="resume: успешно выгруженные chain_attempt_id")
    ap.add_argument("--fail-file", default="roles_v2_failed.txt",
                    help="сюда пишутся id полностью упавших батчей")
    ap.add_argument("--batch-size", type=int, default=500)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--log-every", type=int, default=5)
    args = ap.parse_args()

    if not args.conn:
        print("FATAL: CONN пустой", file=sys.stderr)
        sys.exit(1)
    if subprocess.run(["psql", args.conn, "-c", "SELECT 1"],
                      capture_output=True).returncode != 0:
        print("FATAL: SELECT 1 упал (проверьте --conn/PGPASSWORD/сертификат)",
              file=sys.stderr)
        sys.exit(1)

    # ─── список chain_attempt_id ───
    if args.ids_file:
        ids = [l.strip() for l in Path(args.ids_file).read_text().splitlines()
               if l.strip()]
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
    print(f"already done: {len(done)}  todo: {len(todo)}", flush=True)

    # ─── накопление (агрегаты малы) + ранее выгруженные (resume) ───
    by_chain = load_existing(args.out)
    n_existing = len(by_chain)

    done_f = open(args.done_file, "a")
    fail_f = open(args.fail_file, "a")
    fail_list = []
    t0 = time.time()
    n_batches = (len(todo) + args.batch_size - 1) // args.batch_size
    ok_batches = 0

    try:
        for bi in range(n_batches):
            batch = todo[bi * args.batch_size:(bi + 1) * args.batch_size]
            fail_list.clear()
            rows = download_batch(args.conn, batch, args.timeout, fail_list)
            for obj in rows:
                rec = _normalize(obj)
                if rec is not None:
                    by_chain[rec["chain_attempt_id"]] = rec

            failed_set = set(fail_list)
            if not failed_set:
                for cid in batch:  # батч успешен — все ID в done
                    done_f.write(str(cid) + "\n")
                ok_batches += 1
            else:
                for cid in failed_set:  # батч упал — только id в fail
                    fail_f.write(str(cid) + "\n")
            done_f.flush()
            fail_f.flush()

            # промежуточная запись — чтобы при обрыве не потерять выгруженное
            if n_batches and ((bi + 1) % args.log_every == 0 or bi + 1 == n_batches):
                write_out(args.out, by_chain)
                el = time.time() - t0
                rate = (bi + 1) / el if el > 0 else 0
                eta = (n_batches - bi - 1) / rate if rate > 0 else 0
                print(f"[{bi + 1}/{n_batches}] ok_batches={ok_batches} "
                      f"rows={len(by_chain)} elapsed={el:.1f}s "
                      f"rate={rate:.2f}b/s eta={eta:.0f}s", flush=True)
    finally:
        write_out(args.out, by_chain)
        done_f.close()
        fail_f.close()

    tot_res = sum(r["n_results"] for r in by_chain.values())
    n_nonzero = sum(1 for r in by_chain.values() if r["n_results"] > 0)
    print(f"DONE. out={args.out}  rows={len(by_chain)} "
          f"(existing {n_existing})  sum(n_results)={tot_res}  "
          f"chains_with_n_results>0={n_nonzero}  "
          f"elapsed={time.time() - t0:.1f}s", flush=True)
    if Path(args.fail_file).exists() and Path(args.fail_file).stat().st_size > 0:
        print(f"WARN: failed chain ids in {args.fail_file}", flush=True)


if __name__ == "__main__":
    main()

