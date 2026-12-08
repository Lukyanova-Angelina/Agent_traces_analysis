#!/usr/bin/env python3
"""Unit-тесты для ``parquet_source.py`` (фаза 5a).

Запуск через pytest (если установлен)::

    pytest tests/test_parquet_source.py -v

Либо напрямую (без pytest) — runner в конце файла::

    python tests/test_parquet_source.py

Тесты НЕ подключаются к БД и НЕ читают ``.env``. ``actions_json`` в тестах
разбирается только для 3 реальных строк (те же, что в recon), причём контент
берётся из per-chain источников ``data_postgres/missing_parts/<id>.jsonl.gz``
(байт-в-байт совпадают с ``actions_json`` parquet), чтобы не декодировать
row group большого parquet. См. ``ACTIONS_JSON_SCHEMA.md``.
"""
from __future__ import annotations

import csv
import gzip
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src" / "agent_traces"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import parquet_source as ps  # noqa: E402

PARQUET = REPO_ROOT / "data_postgres" / "features_compact_all.parquet"
PARTS = REPO_ROOT / "data_postgres" / "missing_parts"

# Те же 3 строки, что в recon (Шаг 1): n_actions 1 / 20 / 2615.
SMOKE_ROWS = [
    ("001a59ce-159e-5ce5-aede-cc59001f435f", 1),
    ("000a0190-9f3d-5db3-aaed-0dceaa9b0a27", 20),
    ("a1673180-2f45-5ac9-831f-c88ad16919c4", 2615),
]


def _load_gz_actions(chain_id: str) -> list:
    """Читает ``actions`` из per-chain источника (эквивалент ``actions_json``)."""
    with gzip.open(PARTS / f"{chain_id}.jsonl.gz", "rt", encoding="utf-8") as f:
        csv.field_size_limit(sys.maxsize)
        obj = json.loads(next(csv.reader(f))[0])
    return obj.get("actions", [])


def _capture_stderr(fn) -> str:
    """Возвращает текст, записанный в ``sys.stderr`` во время ``fn()``."""
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        fn()
    return buf.getvalue()


# ─── parse_actions_json ───
def test_parse_empty_cases():
    assert ps.parse_actions_json("[]") == []
    assert ps.parse_actions_json(None) == []
    assert ps.parse_actions_json("") == []
    assert ps.parse_actions_json("   ") == []


def test_parse_invalid_json_returns_empty_and_warns():
    assert ps.parse_actions_json("invalid json") == []
    err = _capture_stderr(lambda: ps.parse_actions_json("invalid json"))
    assert "WARN" in err and "json.loads" in err


def test_parse_expected_mapping():
    r = ps.parse_actions_json(
        '[{"tool_name": "x", "arguments": "{}", "event_id": 1}]'
    )
    assert len(r) == 1
    row = r[0]
    assert row["action"] == "x"
    assert row["arguments"] == "{}"
    assert row["event_order"] == 1  # event_id(int) → event_order
    assert row["trace_stream_id"] is None
    assert row["tool_call_id"] is None
    assert row["step_attempt_id"] is None
    assert row["arguments_json"] == "{}"


def test_parse_string_event_id_uses_index():
    # реальный случай: event_id — строка → позиционный индекс
    payload = json.dumps([
        {"tool_name": "read", "arguments": {"path": "a"}, "event_id": "sha256:...#c:0"},
        {"tool_name": "exec", "arguments": {"command": "ls"}, "event_id": "sha256:...#c:1"},
    ])
    r = ps.parse_actions_json(payload)
    assert [x["event_order"] for x in r] == [0, 1]
    assert r[0]["arguments"] == {"path": "a"}
    assert r[0]["arguments_json"] == '{"path": "a"}'


def test_parse_list_and_dict_inputs():
    assert ps.parse_actions_json([{"tool_name": "a"}])[0]["action"] == "a"
    assert ps.parse_actions_json({"tool_name": "b"})[0]["action"] == "b"
    assert ps.parse_actions_json({"actions": [{"tool_name": "c"}]})[0]["action"] == "c"


def test_parse_action_alias_and_outcome():
    r = ps.parse_actions_json(
        '[{"action": "z", "outcome": "confirmed_success", '
        '"result_text_wire": "ok"}]'
    )[0]
    assert r["action"] == "z"
    assert r["action_status"] == "confirmed_success"
    assert r["result_text"] == "ok"


def test_parse_skips_non_dict_elements():
    r = ps.parse_actions_json('[1, "x", {"tool_name": "ok"}]')
    assert len(r) == 1 and r[0]["action"] == "ok"
    assert "WARN" in _capture_stderr(
        lambda: ps.parse_actions_json('[1, "x", {"tool_name": "ok"}]')
    )


# ─── to_bool ───
def test_to_bool():
    assert ps.to_bool("t") is True
    assert ps.to_bool("f") is False
    assert ps.to_bool(True) is True
    assert ps.to_bool(False) is False
    assert ps.to_bool(1) is True
    assert ps.to_bool(0) is False
    assert ps.to_bool(None) is None
    assert ps.to_bool("") is None
    assert ps.to_bool(float("nan")) is None
    assert ps.to_bool("garbage") is None


# ─── чтение parquet (только при наличии файла; без actions_json) ───
def test_iter_parquet_rows_small_columns():
    if not PARQUET.exists():
        print("[skip] parquet не найден")
        return
    total = 0
    batches = 0
    for batch in ps.iter_parquet_rows(
        PARQUET, ["chain_attempt_id", "n_actions"], chunk_size=500
    ):
        batches += 1
        total += len(batch)
        assert set(batch[0].keys()) == {"chain_attempt_id", "n_actions"}
    assert total == 17857
    assert batches == 36  # ceil(17857 / 500)


def test_load_metadata_df():
    if not PARQUET.exists():
        print("[skip] parquet не найден")
        return
    df = ps.load_metadata_df(PARQUET)
    assert len(df) == 17857
    assert df["chain_attempt_id"].nunique() == 17857
    assert "actions_json" not in df.columns
    for col in ("harness", "model_identifier", "is_canary",
                "dataset_task_id", "full_pass", "task_score"):
        assert col in df.columns, col
    # full_pass → bool/None
    assert set(df["full_pass"].dropna().unique().tolist()) <= {True, False}
    assert df["full_pass"].isna().sum() == 6810


# ─── smoke на 3 реальных строках (те же, что в recon) ───
def test_smoke_three_real_rows():
    if not PARTS.exists():
        print("[skip] missing_parts не найден")
        return
    import pandas as pd

    records = []
    for chain_id, n_actions in SMOKE_ROWS:
        if not (PARTS / f"{chain_id}.jsonl.gz").exists():
            print(f"[skip] нет источника для {chain_id}")
            return
        acts = _load_gz_actions(chain_id)
        assert len(acts) == n_actions, (chain_id, len(acts), n_actions)
        payload = json.dumps(acts, ensure_ascii=False, separators=(",", ":"))
        for act in ps.parse_actions_json(payload):
            act["chain_attempt_id"] = chain_id
            records.append(act)

    df = pd.DataFrame.from_records(records)
    print(f"\n[smoke] DataFrame: {df.shape}")
    print(df[["chain_attempt_id", "action", "arguments", "event_order"]].head(5).to_string())
    # непустые action / arguments / event_order
    assert df["action"].notna().all()
    assert df["arguments"].apply(lambda a: a not in (None, {}, "")).all()
    assert df["event_order"].notna().all()
    # то же число действий, что n_actions
    assert len(df) == sum(n for _, n in SMOKE_ROWS)


def _run_all():
    """Простой runner без pytest: собирает test_* и печатает passed/failed."""
    import traceback

    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    passed = failed = 0
    for fn in tests:
        try:
            fn()
        except AssertionError:
            failed += 1
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
        except Exception:
            failed += 1
            print(f"ERROR {fn.__name__}")
            traceback.print_exc()
        else:
            passed += 1
            print(f"pass {fn.__name__}")
    print(f"\n{passed} passed, {failed} failed ({len(tests)} total)")
    return failed


if __name__ == "__main__":
    sys.exit(1 if _run_all() else 0)

