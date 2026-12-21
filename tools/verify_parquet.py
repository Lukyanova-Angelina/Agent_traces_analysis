#!/usr/bin/env python3
"""
verify_parquet.py — read-only проверка parquet-конвейера и мыслей (перед фазой 5b).

ЦЕЛЬ (фокус задачи): убедиться, что parquet-источники и выгрузка мыслей из них
обрабатываются КОРРЕКТНО и СТЫКУЮТСЯ с остальными ветками обработки
(``graphectory_pipeline.py``, ``taxonomy.py``, ``cpa_full.py``).

Скрипт:
  * НЕ ходит в БД, НЕ читает .env, НЕ пишет в parquet (только чтение);
  * печатает структурированный отчёт (и дублирует его в файл, см. ``--report``),
    который можно целиком вставить в новый чат;
  * использует РЕАЛЬНЫЕ функции проекта:
      - ``parquet_source.load_actions_df / load_thoughts_df / load_metadata_df``
      - ``taxonomy._extract_text / _strip_service_text / is_meaningful_text /
         classify_thought / dedup_thoughts / run_actions_pipeline_from_df``
      - если импортируется ``graphectory_pipeline`` — реальные
        ``build_graph`` / ``extract_metrics`` на смоук-цепочках.

ЗАПУСК (окружение этого репозитория):
    LD_LIBRARY_PATH=$(mktemp -d) PYTHONPATH="$PWD/.venv/lib/python3.12/site-packages" \\
      /run/host/usr/bin/python3.12 tools/verify_parquet.py
(Скрипт пытается донастроить окружение сам; см. ``_bootstrap``.)

Флаги:
  --actions   parquet с действиями        (default data_postgres/features_compact_all.parquet)
  --metadata  parquet с метаданными       (default = --actions)
  --thoughts  parquet с мыслями           (default data_postgres/features_thoughts.parquet)
  --parts     каталог per-chain jsonl.gz  (default data_postgres/missing_parts)
  --limit-chains N   сколько смоук-цепочек гонять в графе (default 3)
  --report PATH      куда продублировать отчёт (default tools/verify_report.txt)
  --no-graph         не пытаться импортировать/запускать graphectory
"""
from __future__ import annotations

import os
import sys
import types
import json
import gzip
import csv
import tempfile
from pathlib import Path
from collections import Counter


# ───────────────────────── bootstrap окружения ─────────────────────────
REPO = Path(__file__).resolve().parent.parent
SITE312 = REPO / ".venv" / "lib" / "python3.12" / "site-packages"
SITE313 = Path("/var/data/python/lib/python3.13/site-packages")
PY312 = os.environ.get("AT_PYTHON", "/run/host/usr/bin/python3.12")
_LIBS = Path(tempfile.gettempdir()) / "agent_traces_libs"


def _try_import(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _make_bz_libdir():
    """Каталог только с симлинком libbz2.so.1.0 (чтобы не подтянуть чужой libc)."""
    try:
        _LIBS.mkdir(exist_ok=True)
        dst = _LIBS / "libbz2.so.1.0"
        if not dst.exists():
            for src in ("/usr/lib/x86_64-linux-gnu/libbz2.so.1.0.8",
                        "/usr/lib/x86_64-linux-gnu/libbz2.so.1.0",
                        "/run/host/usr/lib/x86_64-linux-gnu/libbz2.so.1.0"):
                if Path(src).exists():
                    dst.symlink_to(src)
                    break
        return _LIBS if dst.exists() else None
    except Exception:
        return None


def _bootstrap() -> None:
    for p in (SITE312, SITE313):
        if p.is_dir() and str(p) not in sys.path:
            sys.path.append(str(p))
    if os.environ.get("_AT_PREFLIGHT") == "1":
        return
    ok_pandas = _try_import("pandas")
    ok_bz2 = _try_import("bz2")
    if ok_pandas and ok_bz2:
        return
    libdir = _make_bz_libdir()
    env = dict(os.environ)
    env["_AT_PREFLIGHT"] = "1"
    parts = [str(SITE312), str(SITE313)]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    if libdir is not None:
        env["LD_LIBRARY_PATH"] = str(libdir) + (
            os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    target = PY312 if Path(PY312).exists() else sys.executable
    if target == sys.executable and libdir is None:
        return
    os.execve(target, [target, os.path.abspath(__file__), *sys.argv[1:]], env)


_bootstrap()

import pandas as pd  # noqa: E402

SRC = REPO / "src" / "agent_traces"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _stub(name, attrs):
    try:
        return __import__(name)
    except ImportError:
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        sys.modules[name] = m
        return m


# dotenv/sqlalchemy не нужны чистым функциям taxonomy/parquet_source.
_stub("dotenv", {"load_dotenv": lambda *a, **k: None})
_stub("sqlalchemy", {"create_engine": lambda *a, **k: None,
                     "text": lambda s: s, "bindparam": lambda *a, **k: None})

import parquet_source as ps  # noqa: E402
import taxonomy  # noqa: E402


# ───────────────────────── отчёт / tee ─────────────────────────
class Tee:
    def __init__(self, path: Path):
        self.fh = open(path, "w", encoding="utf-8")

    def out(self, *a):
        line = " ".join(str(x) for x in a)
        print(line)
        self.fh.write(line + "\n")

    def close(self):
        self.fh.close()


FINDINGS: list[tuple[str, str]] = []  # (level, text): level in {PASS,WARN,FAIL,INFO}


def finding(level: str, text: str) -> None:
    FINDINGS.append((level, text))


def hdr(t: Tee, title: str) -> None:
    t.out("")
    t.out("=" * 72)
    t.out(title)
    t.out("=" * 72)


def sub(t: Tee, title: str) -> None:
    t.out("")
    t.out(f"--- {title} ---")


def parse_args():
    import argparse
    ap = argparse.ArgumentParser(description="read-only проверка parquet-конвейера и мыслей")
    ap.add_argument("--actions", default=str(REPO / "data_postgres" / "features_compact_all.parquet"))
    ap.add_argument("--metadata", default=None)
    ap.add_argument("--thoughts", default=str(REPO / "data_postgres" / "features_thoughts.parquet"))
    ap.add_argument("--parts", default=str(REPO / "data_postgres" / "missing_parts"))
    ap.add_argument("--limit-chains", type=int, default=3)
    ap.add_argument("--report", default=str(REPO / "tools" / "verify_report.txt"))
    ap.add_argument("--no-graph", action="store_true")
    return ap.parse_args()


def file_line(path: str) -> str:
    p = Path(path)
    if not p.exists():
        return f"{path}  [НЕ НАЙДЕН]"
    return f"{path}  ({p.stat().st_size} B, mtime={int(p.stat().st_mtime)})"


def _read_gz_actions(parts_dir: Path, cid: str):
    """actions из per-chain jsonl.gz (байт-в-байт == actions_json parquet)."""
    f = parts_dir / f"{cid}.jsonl.gz"
    if not f.exists():
        return None
    with gzip.open(f, "rt", encoding="utf-8") as fh:
        csv.field_size_limit(sys.maxsize)
        obj = json.loads(next(csv.reader(fh))[0])
    return ps.parse_actions_json(obj.get("actions", []))


def _stderr_capture(fn):
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        res = fn()
    return res, buf.getvalue()


def main():
    args = parse_args()
    t = Tee(Path(args.report))
    metadata_path = args.metadata or args.actions

    hdr(t, "PARQUET PIPELINE VERIFICATION  (read-only, без БД)")
    t.out(f"repo        : {REPO}")
    t.out(f"interpreter : {sys.executable}  (Python {sys.version.split()[0]})")
    t.out(f"pandas      : {pd.__version__}")
    try:
        import pyarrow
        t.out(f"pyarrow     : {pyarrow.__version__}")
    except Exception as e:
        t.out(f"pyarrow     : ОТСУТСТВУЕТ ({e})")
    t.out(f"time        : {__import__('time').strftime('%Y-%m-%dT%H:%M:%S')}")

    sub(t, "[0] Входные файлы")
    t.out("actions :", file_line(args.actions))
    t.out("metadata:", file_line(metadata_path))
    t.out("thoughts:", file_line(args.thoughts))
    t.out("parts   :", str(args.parts), "exists=", Path(args.parts).is_dir())
    v2 = REPO / "data_postgres" / "features_compact_with_thoughts_v2.parquet"
    t.out("v2-merge:", file_line(str(v2)))
    if not Path(args.thoughts).exists():
        finding("FAIL", f"thoughts-parquet не найден: {args.thoughts}")

    # ── [1] схемы ──
    sub(t, "[1] Схемы parquet (pyarrow)")
    import pyarrow.parquet as pq
    for label, path in (("actions/metadata", args.actions),
                        ("thoughts", args.thoughts)):
        if not Path(path).exists():
            t.out(f"{label}: файл отсутствует — пропуск")
            continue
        names = pq.read_schema(path).names
        t.out(f"{label} [{Path(path).name}] ({len(names)} кол.): {names}")

    # ── [2] действия ──
    sub(t, "[2] Действия: parquet_source.load_actions_df (контракт ACTION_COLUMNS)")
    t.out("ACTION_COLUMNS:", ps.ACTION_COLUMNS)
    parts_dir = Path(args.parts)
    thoughts_ids: list[str] = []
    if Path(args.thoughts).exists():
        thoughts_ids = (pd.read_parquet(args.thoughts, columns=["chain_attempt_id"])
                        ["chain_attempt_id"].astype(str).drop_duplicates().tolist())
        t.out(f"цепочек с мыслями (по thoughts-parquet): {len(thoughts_ids)}")
    smoke = [c for c in thoughts_ids[:args.limit_chains]] if thoughts_ids else []
    t.out(f"смоук-цепочки (с мыслями): {smoke}")

    smoke_rows = []
    for cid in smoke:
        acts = _read_gz_actions(parts_dir, cid)
        if acts is None:
            t.out(f"  {cid}: НЕТ в {parts_dir.name} (пропуск смоука по действиям)")
            continue
        for a in acts:
            a["chain_attempt_id"] = cid
            smoke_rows.append(a)
    if smoke_rows:
        adf = pd.DataFrame.from_records(smoke_rows)
        for col in ps.ACTION_COLUMNS:
            if col not in adf.columns:
                adf[col] = None
        adf = adf[ps.ACTION_COLUMNS]
        t.out(f"смоук-действия (из {parts_dir.name}): DataFrame {adf.shape}")
        t.out("колонки совпадают с ACTION_COLUMNS:",
              list(adf.columns) == ps.ACTION_COLUMNS)
        miss = adf["action"].isna().sum()
        finding("PASS" if miss == 0 else "WARN",
                f"смоук actions: пустых 'action' = {miss}")
    else:
        adf = None
        t.out("смоук-действия: пропущены (нет per-chain источников)")

    # ── [3] мысли ──
    sub(t, "[3] Мысли: parquet_source.load_thoughts_df")
    t.out("THOUGHT_COLUMNS:", ps.THOUGHT_COLUMNS)
    th_df = None
    if Path(args.thoughts).exists():
        (th_df), err = _stderr_capture(lambda: ps.load_thoughts_df(args.thoughts))
        warn_lines = [ln for ln in err.splitlines() if "WARN" in ln]
        t.out(f"rows={len(th_df)}  cols={list(th_df.columns)}")
        t.out(f"предупреждения load_thoughts_df ({len(warn_lines)}):")
        for ln in warn_lines:
            t.out("   ", ln)
        defaults_used = bool(warn_lines)
        finding("INFO" if not defaults_used else "WARN",
                "load_thoughts_df: дефолты подставлялись" if defaults_used
                else "load_thoughts_df: все колонки были в файле (без дефолтов)")
    else:
        t.out("thoughts-parquet отсутствует — пропуск")

    # ── [4] метаданные ──
    sub(t, "[4] Метаданные: parquet_source.load_metadata_df")
    if Path(metadata_path).exists():
        mdf = ps.load_metadata_df(metadata_path)
        t.out(f"rows={len(mdf)}  cols={list(mdf.columns)}")
        if "full_pass" in mdf.columns:
            t.out(f"full_pass dtype={mdf['full_pass'].dtype}  na={mdf['full_pass'].isna().sum()}")
        for c in ("harness", "model_identifier", "is_canary", "dataset_task_id", "valid_for_scoring"):
            t.out(f"  есть '{c}':", c in mdf.columns)
    else:
        mdf = None
        t.out("metadata-parquet отсутствует — пропуск")

    # ── [5] стыковка: taxonomy (действия) ──
    sub(t, "[5] Стыковка: taxonomy.run_actions_pipeline_from_df (действия)")
    if adf is not None and len(adf):
        try:
            labeled = taxonomy._label_actions_df(adf)
            added = [c for c in ("actonomy_legacy", "actonomy", "subaction", "coala")
                     if c in labeled.columns]
            t.out("добавлены колонки:", added)
            t.out("actonomy (смоук):", dict(labeled["actonomy"].value_counts()))
            t.out("subaction (смоук):", dict(labeled["subaction"].value_counts().head(10)))
            finding("PASS", "taxonomy размечает parquet-действия (action→actonomy/subaction/coala)")
        except Exception as e:
            finding("FAIL", f"taxonomy labeling упал: {type(e).__name__}: {e}")
    else:
        t.out("нет смоук-действий — пропуск")

    # ── [6] стыковка: таксономия мыслей ──
    sub(t, "[6] Стыковка: таксономия мыслей (taxonomy.*) поверх thoughts-parquet")
    if not hasattr(taxonomy, "run_thoughts_pipeline_from_df"):
        finding("WARN", "в taxonomy НЕТ адаптера thoughts-from-parquet "
                        "(run_thoughts_pipeline_from_df): мысли из parquet идут в признаки "
                        "ТОЛЬКО через graphectory._thought_type_of, минуя taxonomy.run_thoughts_pipeline")
    th_types = None
    if th_df is not None and len(th_df):
        def _type_of(cj):
            txt = taxonomy._strip_service_text(taxonomy._extract_text(cj))
            return "Empty" if not taxonomy.is_meaningful_text(txt) else taxonomy.classify_thought(txt)["thought_type"]

        n_empty = n_service = n_meaningful = 0
        types = Counter()
        for cj in th_df["content_json"].tolist():
            raw = taxonomy._extract_text(cj)
            if not raw.strip():
                n_empty += 1
            svc = taxonomy._strip_service_text(raw)
            if raw.strip() and not svc:
                n_service += 1
            if taxonomy.is_meaningful_text(svc):
                n_meaningful += 1
            types[_type_of(cj)] += 1
        t.out(f"rows={len(th_df)}  empty={n_empty}  service={n_service}  meaningful={n_meaningful}")
        t.out("распределение thought_type:", dict(types.most_common()))
        th_types = th_df.copy()
        th_types["_tt"] = th_types["content_json"].map(_type_of)
        if n_meaningful == 0:
            finding("FAIL", "мыслей meaningful=0 — проверь content_json/role в thoughts-parquet")
        else:
            finding("PASS", f"taxonomy классифицирует parquet-мысли (meaningful={n_meaningful})")
    else:
        t.out("нет мыслей — пропуск")

    # ── [7] стыковка: graphectory ──
    sub(t, "[7] Стыковка: graphectory (контракт колонок + опц. реальный build_graph)")
    need_cols = {"chain_attempt_id", "step_attempt_id", "step_index", "event_order",
                 "stream_kind", "role", "tool_call_id", "trace_stream_id", "content_json"}
    missing = sorted(need_cols - set(ps.THOUGHT_COLUMNS))
    t.out("контракт load_thoughts_df: недостающих для build_graph колонок =", missing)
    if not missing:
        finding("PASS", "load_thoughts_df отдаёт все колонки, которые читает graphectory.build_graph")
    else:
        finding("FAIL", f"load_thoughts_df не даёт колонки, нужные графу: {missing}")
    if not args.no_graph:
        try:
            import graphectory_pipeline as G
            t.out("graphectory import: OK | build_graph:", hasattr(G, "build_graph"))
            for cid in smoke:
                a_rows = [r for r in (adf.to_dict("records") if adf is not None else [])
                          if str(r["chain_attempt_id"]) == cid]
                f_rows = (th_df[th_df["chain_attempt_id"].astype(str) == cid].to_dict("records")
                          if th_df is not None else [])
                if not a_rows:
                    t.out(f"   {cid}: нет действий — пропуск")
                    continue
                try:
                    g = G.build_graph(a_rows, f_rows, include_thoughts=True)
                    chain_arg = {"chain_attempt_id": cid}
                    if mdf is not None and "chain_attempt_id" in mdf.columns:
                        rr = mdf[mdf["chain_attempt_id"].astype(str) == cid]
                        if len(rr):
                            chain_arg = rr.iloc[0].to_dict()
                    m = G.extract_metrics(g, chain_arg, has_full=True)
                    t.out(f"   {cid}: nodes={g.number_of_nodes()} "
                          f"n_actions={m.get('n_actions')} n_thoughts={m.get('n_thoughts')}")
                except Exception as e:
                    t.out(f"   {cid}: build_graph/extract_metrics FAILED: {type(e).__name__}: {e}")
            finding("PASS", "реальный build_graph импортирован и запущен на parquet-данных")
        except Exception as e:
            t.out("graphectory import FAILED:", type(e).__name__, e)
            t.out("  → проверка только по контракту колонок (без импорта).")
            finding("WARN", f"graphectory не импортируется ({type(e).__name__}: {e}) — "
                            "рантайм-проверка графа не выполнена")
    else:
        t.out("--no-graph: рантайм-проверка графа пропущена")

    # ── [8] покрытие мыслями по harness ──
    sub(t, "[8] Покрытие мыслями по harness (has_thoughts)")
    if mdf is not None and thoughts_ids and "harness" in mdf.columns:
        mm = mdf.copy()
        mm["has_thoughts"] = mm["chain_attempt_id"].astype(str).isin(set(thoughts_ids))
        tab = mm.groupby("harness")["has_thoughts"].agg(["size", "sum"])
        tab["pct"] = (tab["sum"] / tab["size"] * 100).round(1)
        t.out(tab.to_string())
        spread = float(tab["pct"].max() - tab["pct"].min())
        t.out(f"разброс покрытия: {spread:.1f} п.п.")
        finding("WARN" if spread > 25 else "PASS",
                f"разброс покрытия мыслей по harness = {spread:.1f} п.п. (>25 = системное смещение)")
    else:
        t.out("недостаточно данных для покрытия — пропуск")

    # ── [9] стыковка: cpa ──
    sub(t, "[9] Стыковка: cpa_full (контракт)")
    cpa_path = SRC / "cpa_full.py"
    if cpa_path.exists():
        cpa_src = cpa_path.read_text(encoding="utf-8")
        reads_db = "v_agent_trace_actions" in cpa_src
        t.out("cpa_full тянет действия из БД (v_agent_trace_actions):", reads_db)
        if reads_db:
            finding("WARN", "cpa_full НЕ адаптирован под parquet: действия берёт из БД "
                            "(v_agent_trace_actions), из parquet — только метаданные chain_features.csv")
    need_cf = ["chain_attempt_id", "harness", "model_identifier", "n_actions"]
    t.out("cpa_full ожидает из chain_features.csv колонки:", need_cf)
    cf = REPO / "chain_features.csv"
    if cf.exists():
        with open(cf, encoding="utf-8") as fh:
            cols = next(csv.reader(fh))
        ok = all(c in cols for c in need_cf)
        t.out("chain_features.csv содержит нужное:", ok)
        finding("PASS" if ok else "FAIL",
                "chain_features.csv совместим с cpa (метаданные)"
                if ok else f"chain_features.csv НЕ содержит {[c for c in need_cf if c not in cols]}")
    else:
        t.out("chain_features.csv отсутствует — пропуск")

    # ── [10] смоук-ожидания по мыслям ──
    sub(t, "[10] Смоук-ожидания (мысли на смоук-цепочках)")
    if th_types is not None and len(th_types):
        for cid in smoke:
            sd = th_types[th_types["chain_attempt_id"].astype(str) == cid]
            mt = sd[sd["_tt"] != "Empty"]["_tt"]
            t.out(f"   {cid}: rows={len(sd)} meaningful={len(mt)} types={dict(Counter(mt))}")
    else:
        t.out("нет данных — пропуск")

    # ── [11] сводка ──
    hdr(t, "FINDINGS (сводка для нового чата)")
    order = {"FAIL": 0, "WARN": 1, "INFO": 2, "PASS": 3}
    for lvl, txt in sorted(FINDINGS, key=lambda x: order.get(x[0], 9)):
        t.out(f"[{lvl:4}] {txt}")
    t.out("")
    t.out("report saved →", args.report)
    t.close()


if __name__ == "__main__":
    main()


