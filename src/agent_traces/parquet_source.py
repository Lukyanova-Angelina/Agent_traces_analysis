#!/usr/bin/env python3
"""
parquet_source.py — адаптер parquet-источника для pipeline (фаза 5a).

Задача модуля — заменить SQL/CSV-источники (`v_agent_trace_actions`,
`actions_with_taxonomy.csv`, `v_chain_attempts`) на parquet-файлы, которые
собираются вне БД:

* ``data_postgres/features_compact_all.parquet`` (17 857 × 20) — метаданные
  попытки + компактизованный поток действий в колонке ``actions_json``
  (строка JSON, ``json.dumps(actions, ensure_ascii=False, separators=(",",":"))``;
  среднее ≈1 МБ, максимум 226 МБ на одно значение);
* отдельный parquet мыслей (см. ``data_postgres/download_thoughts.py``).

Публичные функции:

* :func:`iter_parquet_rows` — потоковая итерация по батчам parquet (не грузит
  файл целиком);
* :func:`parse_actions_json` — ``actions_json`` (str/list/dict/None) → список
  словарей с нормализованными ключами (никогда не падает — при ошибке ``[]`` +
  предупреждение в stderr);
* :func:`load_actions_df` — действия всех/заданных попыток в DataFrame,
  совместимом с ``taxonomy.run_actions_pipeline_from_df`` и
  ``graphectory_pipeline.build_graph``;
* :func:`load_metadata_df` — метаданные попытки без ``actions_json``.

Ограничения (см. ``ACTIONS_JSON_SCHEMA.md``/``PARQUET_PIPELINE.md``):

* row group этого parquet ≈ 2 000 строк / ≈2 ГБ несжато; pyarrow материализует
  колонку целиком на row group, поэтому пиковая память ≈ размер одного row group,
  а «построчно» обрабатываются уже распарсенные строки.
* в сырых действиях НЕТ ``step_index`` и ``event_id`` — целое; ``event_order``
  берётся из ``event_order``/``event_id`` если это ``int``, иначе — позиционный
  индекс в списке (как требует ТЗ).
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd

try:  # pyarrow — основной движок; при отсутствии дадим понятную ошибку
    import pyarrow.parquet as pq
except ImportError as _exc:  # pragma: no cover - зависит от окружения
    pq = None
    _PQ_IMPORT_ERROR = _exc
else:
    _PQ_IMPORT_ERROR = None


# ─── порядок колонок ───
# Действия: сначала нормализованные ключи, затем «проброс» служебных полей,
# которые нужны графу (graphectory_pipeline.build_graph).
ACTION_COLUMNS = [
    "chain_attempt_id",
    "step_attempt_id",
    "step_index",
    "event_order",
    "action",
    "arguments",
    "arguments_json",
    "action_status",
    "result_text",
    "tool_call_id",
    "action_block_index",
    "agent_session_key",
    "trace_stream_id",
]

# Метаданные (всё, кроме actions_json). Порядок — как в parquet, без actions_json.
METADATA_COLUMNS = [
    "chain_attempt_id",
    "harness",
    "model_identifier",
    "status",
    "valid_for_scoring",
    "is_canary",
    "dataset_task_id",
    "dataset_family",
    "full_pass",
    "task_score",
    "expected_step_count",
    "completed_step_count",
    "chain_completed_fraction",
    "end_to_end_seconds",
    "input_tokens",
    "output_tokens",
    "total_tokens",
]

_DEFAULT_CHUNK = 100

# Колонки thoughts-parquet, приведённые к виду, который ожидает
# graphectory_pipeline.build_graph (full_rows). ``content`` переименовывается
# в ``content_json``; недостающие (step_index/stream_kind/role/tool_call_id/
# trace_stream_id) добиваются значениями по умолчанию.
THOUGHT_COLUMNS = [
    "chain_attempt_id",
    "step_attempt_id",
    "step_index",
    "event_order",
    "stream_kind",
    "role",
    "tool_call_id",
    "trace_stream_id",
    "content_json",
]


def warn(msg: str) -> None:
    """Печатает предупреждение в stderr (не роняет прогон)."""
    print(f"[parquet_source] WARN: {msg}", file=sys.stderr)


def _require_pyarrow() -> None:
    if pq is None:  # pragma: no cover - зависит от окружения
        raise ImportError(
            "pyarrow не установлен — чтение parquet невозможно. "
            f"Исходная ошибка импорта: {_PQ_IMPORT_ERROR}"
        )


# ─── преобразование 't'/'f'/True/False/None → bool/None ───
_TRUE = {"t", "true", "1", "yes", "y"}
_FALSE = {"f", "false", "0", "no", "n"}
_NULLISH = {"", "nan", "none", "null"}


def to_bool(v):
    """``'t'``/``'f'``/``True``/``False``/``1``/``0``/``None`` → ``bool``/``None``.

    Неизвестные значения → ``None`` (не роняем). NaN/пусто → ``None``.
    """
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        if isinstance(v, float) and math.isnan(v):
            return None
        return bool(v)
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    if s in _NULLISH:
        return None
    return None


# ─── нормализация одного действия ───
def _normalize_action(el: dict, index: int) -> dict:
    """Один сырой элемент ``actions_json`` → словарь с нормализованными ключами.

    ``event_order``: из ``event_order`` если это ``int``; иначе из ``event_id``
    если это ``int`` (в реальных данных ``event_id`` — строка, поэтому почти
    всегда используется позиционный ``index``). См. ``ACTIONS_JSON_SCHEMA.md``.
    """
    action = el.get("tool_name")
    if action is None:
        action = el.get("action")

    eo = el.get("event_order")
    if not isinstance(eo, int) or isinstance(eo, bool):
        eid = el.get("event_id")
        if isinstance(eid, int) and not isinstance(eid, bool):
            eo = eid
        else:
            eo = index

    status = el.get("action_status")
    if status is None:
        status = el.get("outcome")

    result_text = el.get("result_text")
    if result_text is None:
        result_text = el.get("result_text_wire")

    args = el.get("arguments")
    if isinstance(args, str) or args is None:
        args_json = args
    else:
        args_json = json.dumps(args, ensure_ascii=False)

    return {
        "action": action,
        "arguments": args,
        "arguments_json": args_json,
        "trace_stream_id": el.get("trace_stream_id"),
        "event_order": eo,
        "action_status": status,
        "result_text": result_text,
        "step_attempt_id": el.get("step_attempt_id"),
        "tool_call_id": el.get("tool_call_id"),
        # проброс для graphectory_pipeline.build_graph
        "step_index": el.get("step_index"),
        "action_block_index": el.get("action_block_index"),
        "agent_session_key": el.get("agent_session_key"),
    }


def parse_actions_json(actions_json) -> list[dict]:
    """``actions_json`` (str/list/dict/None) → список словарей действий.

    Поведение:

    * ``None`` / ``''`` / ``'[]'`` → ``[]``;
    * ``str`` → ``json.loads``; невалидный JSON → ``[]`` + предупреждение;
    * ``list`` → каждый ``dict``-элемент нормализуется (не-dict пропускается);
    * ``dict`` → если есть ключ ``actions`` (list) — берём его; иначе трактуем
      сам dict как одно действие.

    Нормализованные ключи: ``action``, ``arguments``, ``arguments_json``,
    ``trace_stream_id``, ``event_order``, ``action_status``, ``result_text``,
    ``step_attempt_id``, ``tool_call_id`` (+ проброс ``step_index``,
    ``action_block_index``, ``agent_session_key``). ``arguments`` сохраняется
    как есть (dict/list/str) — парсинг делает ``taxonomy``.
    """
    if actions_json is None:
        return []

    data = actions_json
    if isinstance(data, str):
        s = data.strip()
        if not s:
            return []
        try:
            data = json.loads(s)
        except Exception as exc:  # noqa: BLE001 - не падаем, warn и []
            preview = s[:120].replace("\n", " ")
            warn(f"json.loads(actions_json) failed ({type(exc).__name__}: {exc}); "
                 f"preview={preview!r}; returning []")
            return []

    if isinstance(data, dict):
        inner = data.get("actions")
        data = inner if isinstance(inner, list) else [data]

    if not isinstance(data, list):
        warn(f"unexpected actions_json type {type(data).__name__}; returning []")
        return []

    out: list[dict] = []
    for i, el in enumerate(data):
        if not isinstance(el, dict):
            warn(f"element[{i}] is {type(el).__name__}, not dict; skipped")
            continue
        out.append(_normalize_action(el, i))
    return out


# ─── потоковое чтение parquet ───
def iter_parquet_rows(path, columns, chunk_size: int = _DEFAULT_CHUNK,
                      row_groups=None):
    """Итератор по батчам parquet через pyarrow (не грузит файл в память).

    ``yield`` — ``list[dict]`` длиной до ``chunk_size`` строк (одна запись на
    строку). ``row_groups`` (опционально) — список индексов row group: читаются
    только они (нужно для выборки конкретных ``chain_attempt_id`` без скана
    всего ``actions_json``).

    ВАЖНО: pyarrow декодирует колонку целиком на row group (≈2 000 строк / ≈2 ГБ
    для ``actions_json``), поэтому «потоковость» — на уровне батчей, а не строк:
    пиковая память ≈ размер одного row group. См. ``PARQUET_PIPELINE.md``.
    """
    _require_pyarrow()
    pf = pq.ParquetFile(str(path))
    for batch in pf.iter_batches(
        batch_size=chunk_size, columns=list(columns), row_groups=row_groups
    ):
        yield batch.to_pylist()


def _row_groups_for_ids(path, ids: set[str]) -> list[int]:
    """Индексы row group, содержащих хотя бы один id из ``ids``.

    Читает ТОЛЬКО колонку ``chain_attempt_id`` (дёшево), чтобы не сканировать
    весь ``actions_json``. Используется :func:`load_actions_df` при ``chain_ids``.
    """
    _require_pyarrow()
    pf = pq.ParquetFile(str(path))
    groups: list[int] = []
    for rg in range(pf.metadata.num_row_groups):
        col = pf.read_row_group(rg, columns=["chain_attempt_id"]).column(
            "chain_attempt_id"
        )
        if ids & set(col.to_pylist()):
            groups.append(rg)
    return groups


def _read_parquet_safe(path, columns=None) -> pd.DataFrame:
    """``pd.read_parquet`` c fallback на duckdb (если нет pyarrow-движка)."""
    try:
        return pd.read_parquet(path, columns=columns)
    except ImportError:  # pragma: no cover - fallback-путь
        import duckdb

        con = duckdb.connect()
        if columns is None:
            return con.execute("SELECT * FROM read_parquet(?)", [str(path)]).df()
        sel = ", ".join(f'"{c}"' for c in columns)
        return con.execute(
            f"SELECT {sel} FROM read_parquet(?)", [str(path)]
        ).df()


def load_actions_df(path, chunk_size: int = _DEFAULT_CHUNK,
                    chain_ids=None) -> pd.DataFrame:
    """Chunked-чтение parquet → DataFrame действий.

    Читает parquet батчами по ``chunk_size`` строк, парсит ``actions_json``
    построчно (см. :func:`parse_actions_json`) и конкатенирует результат.
    К каждой строке действия добавляется ``chain_attempt_id``.

    ``chain_ids`` (опционально) — ограничить выборку: читаются только row group,
    содержащие эти попытки (см. :func:`_row_groups_for_ids`), и фильтруются
    строки по ``chain_attempt_id``.

    Возвращает DataFrame с колонками :data:`ACTION_COLUMNS` — совместим с
    ``taxonomy.run_actions_pipeline_from_df`` и
    ``graphectory_pipeline.build_graph``. Пустой результат (нет действий) —
    DataFrame с колонками :data:`ACTION_COLUMNS` и 0 строк.
    """
    _require_pyarrow()
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"actions parquet не найден: {path}")

    keep = None
    row_groups = None
    if chain_ids is not None:
        keep = {str(c) for c in chain_ids}
        row_groups = _row_groups_for_ids(path, keep)
        if not row_groups:
            return pd.DataFrame(columns=ACTION_COLUMNS)

    records: list[dict] = []
    for batch in iter_parquet_rows(
        path, ["chain_attempt_id", "actions_json"],
        chunk_size=chunk_size, row_groups=row_groups,
    ):
        for row in batch:
            cid = row.get("chain_attempt_id")
            if keep is not None and str(cid) not in keep:
                continue
            for act in parse_actions_json(row.get("actions_json")):
                act["chain_attempt_id"] = cid
                records.append(act)

    if not records:
        return pd.DataFrame(columns=ACTION_COLUMNS)

    df = pd.DataFrame.from_records(records)
    for col in ACTION_COLUMNS:
        if col not in df.columns:
            df[col] = None
    return df[ACTION_COLUMNS]


def load_metadata_df(path) -> pd.DataFrame:
    """Метаданные попытки БЕЗ ``actions_json`` (колонки :data:`METADATA_COLUMNS`).

    ``full_pass`` конвертируется в ``bool``/``None`` (:func:`to_bool`);
    ``valid_for_scoring``/``is_canary`` остаются как в parquet (``'t'``/``'f'``).
    Читаются только те колонки из :data:`METADATA_COLUMNS`, что есть в схеме.
    """
    _require_pyarrow()
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"metadata parquet не найден: {path}")

    schema_names = set(pq.read_schema(str(path)).names)
    cols = [c for c in METADATA_COLUMNS if c in schema_names]
    df = _read_parquet_safe(path, columns=cols)
    if "chain_attempt_id" in df.columns:
        df["chain_attempt_id"] = df["chain_attempt_id"].astype(str)
    if "full_pass" in df.columns:
        df["full_pass"] = df["full_pass"].map(to_bool)
    return df


def load_thoughts_df(path, chain_ids=None,
                     default_role="assistant",
                     default_stream_kind="tool_trace") -> pd.DataFrame:
    """Мысли/сообщения из parquet → DataFrame для ``build_graph(full_rows=...)``.

    Ожидаемые колонки (ТЗ фазы 5a): ``chain_attempt_id, step_attempt_id,
    step_index, event_order, stream_kind, role, content``. Фактический parquet
    ``download_thoughts.py`` содержит ``chain_attempt_id, step_attempt_id,
    trace_stream_id, event_order, content, tool_call_id`` (без ``role`` /
    ``step_index`` / ``stream_kind``) — недостающие колонки добиваются
    значениями по умолчанию (``default_role``/``default_stream_kind``/None) и
    об этом пишется предупреждение в stderr.

    ``content`` переименовывается в ``content_json`` (как ждёт ``build_graph``;
    разбор делает ``taxonomy._extract_text`` — понимает str/dict/list).
    ``chain_ids`` (опционально) ограничивает выборку. Возвращает DataFrame с
    колонками :data:`THOUGHT_COLUMNS`.
    """
    _require_pyarrow()
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"thoughts parquet не найден: {path}")

    schema_names = set(pq.read_schema(str(path)).names)
    want = ["chain_attempt_id", "step_attempt_id", "step_index", "event_order",
            "stream_kind", "role", "tool_call_id", "trace_stream_id", "content"]
    cols = [c for c in want if c in schema_names]
    df = _read_parquet_safe(path, columns=cols)

    if "content" in df.columns and "content_json" not in df.columns:
        df = df.rename(columns={"content": "content_json"})

    defaults = [
        ("step_index", None),
        ("stream_kind", default_stream_kind),
        ("role", default_role),
        ("tool_call_id", None),
        ("trace_stream_id", None),
        ("content_json", None),
    ]
    for col, default in defaults:
        if col not in df.columns:
            warn(f"thoughts parquet: нет колонки '{col}' → default={default!r}")
            df[col] = default

    if "chain_attempt_id" in df.columns:
        df["chain_attempt_id"] = df["chain_attempt_id"].astype(str)
    if chain_ids is not None:
        keep = {str(c) for c in chain_ids}
        df = df[df["chain_attempt_id"].isin(keep)].reset_index(drop=True)

    return df[THOUGHT_COLUMNS]


