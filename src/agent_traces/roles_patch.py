#!/usr/bin/env python3
"""
roles_patch.py — восстановление 4 колонок X из агрегатов ``roles_v2``.

В parquet-режиме граф (`graphectory_pipeline.build_graph`) получает
``full_rows`` только из thoughts-parquet, где НЕТ строк ``role='tool'`` /
``role='user'``. Поэтому 4 признака вырождаются:

==========================================================================
колонка                      baseline mean   parquet (вырожденное)
==========================================================================
n_results                    27.70           0
n_user_messages              1.568           0
n_actions_without_result     0.718           = n_actions
frac_actions_without_result  0.029           1.0 (инвертированный смысл)
==========================================================================

Модуль пересчитывает их из:
* ``roles_v2`` — агрегаты (``chain_attempt_id``, ``n_results``,
  ``n_user_messages``, ``result_tool_call_ids``), см. ``download_roles_v2.py``;
* списка ``action tool_call_id`` (из ``actions_json`` в
  ``features_compact_all.parquet`` — разведка 0.2 показала, что ``tool_call_id``
  там есть и непустой).

Семантика восстановления воспроизводит ``graphectory_pipeline``:

* ``n_results`` = ``roles.n_results`` (count(*) FILTER role='tool');
* ``n_user_messages`` = ``roles.n_user_messages``;
* ``n_actions_without_result`` = число ДЕЙСТВИЙ с непустым ``tool_call_id``,
  чей ``tool_call_id`` НЕ входит в ``result_tool_call_ids`` (в графе это
  действия без ребра ``call_result``; считаем по строкам, а не по уникальным —
  как в ``extract_metrics``);
* ``frac_actions_without_result`` = ``n_actions_without_result / max(n_actions, 1)``.

Оговорка о сопоставимости с ``baseline_4b``: ``count(*) FILTER role='tool'``
может незначительно отличаться от графового ``n_results`` (в графе результаты
дедупятся по ``(step_attempt_id, tool_call_id)`` и отбрасываются ``NULL``-id).
Если среднее ``n_results`` разойдётся с 27.7 — это первое, что нужно проверить.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

# Streaming-примитивы (вариант B под OOM): читаем actions_json батчами по
# row-group и копим только tool_call_id, НЕ материализуя полные records.
from parquet_source import (  # noqa: E402
    _row_groups_for_ids, iter_parquet_rows, load_actions_df, parse_actions_json,
)

# Колонки, которые восстанавливаются.
RESULT_COLUMNS = [
    "n_results",
    "n_user_messages",
    "n_actions_without_result",
    "frac_actions_without_result",
]

_ROLE_COLS = ["chain_attempt_id", "n_results", "n_user_messages",
              "result_tool_call_ids"]


def _as_id_set(v):
    """Значение поля ``result_tool_call_ids`` → ``set[str]`` (None-safe)."""
    if v is None:
        return set()
    if isinstance(v, float) and pd.isna(v):
        return set()
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except (json.JSONDecodeError, ValueError):
            return {v} if v else set()
    try:
        return {str(x) for x in v if x is not None}
    except TypeError:
        return set()


def load_roles_df(path):
    """roles_v2.parquet → {chain: {n_results, n_user_messages, result_tool_call_ids}}.

    ``result_tool_call_ids`` приводится к ``set[str]``.
    """
    df = pd.read_parquet(path)
    missing = [c for c in _ROLE_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"roles parquet {path}: нет колонок {missing}")
    out = {}
    for _, r in df.iterrows():
        out[str(r["chain_attempt_id"])] = {
            "n_results": int(r["n_results"] or 0),
            "n_user_messages": int(r["n_user_messages"] or 0),
            "result_tool_call_ids": _as_id_set(r["result_tool_call_ids"]),
        }
    return out


def action_tool_call_ids_by_chain(actions_df):
    """DataFrame действий → {chain: [tool_call_id, ...]} (непустые, с повторами).

    Список (а не множество!) — чтобы ``n_actions_without_result`` считался по
    СТРОКАМ действий, как в ``extract_metrics``.
    """
    out = {}
    if actions_df is None or actions_df.empty:
        return out
    sub = actions_df[["chain_attempt_id", "tool_call_id"]].dropna(
        subset=["tool_call_id"])
    for cid, grp in sub.groupby("chain_attempt_id"):
        out[str(cid)] = [str(t) for t in grp["tool_call_id"]]
    return out


def load_action_tcids_from_parquet(actions_path, chain_ids):
    """Действия из parquet → {chain: [tool_call_id, ...]} (STREAMING под OOM).

    Вариант B: читаем только ``["chain_attempt_id", "actions_json"]`` батчами
    по row-group и оставляем лишь непустые ``tool_call_id`` в списках по
    цепочке; НЕ копим полные ``records`` со ``result_text`` (это и убивало
    процесс: ``features_compact_all.parquet`` — 9 row-group, 18.5 ГБ
    распакованного ``actions_json``, ~3.9e5 действий → anon-rss ~19-20 ГБ).

    Семантика 1:1 с прежней обёрткой
    (``load_actions_df`` → ``action_tool_call_ids_by_chain``):
    берутся ``tool_call_id is not None`` (аналог ``dropna``), с повторами
    (список, а не множество), в порядке скана parquet; цепочка попадает в
    результат только если у неё есть ≥1 непустой ``tool_call_id``
    (как ``groupby`` после ``dropna``).
    """
    keep = {str(c) for c in chain_ids}
    out: dict[str, list[str]] = {}
    row_groups = _row_groups_for_ids(actions_path, keep)
    if not row_groups:
        return out

    for batch in iter_parquet_rows(
            actions_path, ["chain_attempt_id", "actions_json"],
            row_groups=row_groups):
        for row in batch:
            cid = row.get("chain_attempt_id")
            if cid is None or str(cid) not in keep:
                continue
            bucket = None
            for act in parse_actions_json(row.get("actions_json")):
                t = act.get("tool_call_id")
                if t is None:
                    continue
                if bucket is None:
                    bucket = out.setdefault(str(cid), [])
                bucket.append(str(t))

    return out


def restore_result_columns(chain_df, roles_by_chain, action_tcids_by_chain, *,
                           n_actions_col="n_actions"):
    """Правит 4 колонки в ``chain_df`` по ``chain_attempt_id``.

    Возвращает ``(df, stats)``. ``df`` — копия ``chain_df`` с перезаписанными
    :data:`RESULT_COLUMNS`. Если цепочки нет в ``roles_by_chain`` — ``n_results``
    и ``n_user_messages`` = 0 (как ``fillna(0)``), а ``n_actions_without_result``
    считается по anti-join (ноль результатов ⇒ все действия без результата).
    """
    df = chain_df.copy()
    n_res, n_user, n_nores, frac = [], [], [], []
    for _, row in df.iterrows():
        cid = str(row["chain_attempt_id"])
        role = roles_by_chain.get(cid) or {}
        nr = int(role.get("n_results", 0) or 0)
        nu = int(role.get("n_user_messages", 0) or 0)
        result_ids = role.get("result_tool_call_ids") or set()
        tcids = action_tcids_by_chain.get(cid, [])
        no_res = sum(1 for t in tcids if t not in result_ids)
        nav = row.get(n_actions_col)
        nav = int(nav) if pd.notna(nav) else 0
        denom = nav if nav else 1
        n_res.append(nr)
        n_user.append(nu)
        n_nores.append(no_res)
        frac.append(no_res / denom)

    df["n_results"] = n_res
    df["n_user_messages"] = n_user
    df["n_actions_without_result"] = n_nores
    df["frac_actions_without_result"] = frac

    # ассерты (смоук): неотрицательные и frac ∈ [0, 1]
    assert (df["n_results"] >= 0).all(), "n_results < 0"
    assert (df["n_user_messages"] >= 0).all(), "n_user_messages < 0"
    assert (df["n_actions_without_result"] >= 0).all(), \
        "n_actions_without_result < 0"
    assert df["frac_actions_without_result"].between(0.0, 1.0).all(), \
        "frac_actions_without_result вне [0, 1]"

    n_with_roles = sum(1 for c in df["chain_attempt_id"].astype(str)
                       if str(c) in roles_by_chain)
    stats = {
        "rows": int(len(df)),
        "with_roles": int(n_with_roles),
        "sum_n_results": int(df["n_results"].sum()),
        "sum_n_user_messages": int(df["n_user_messages"].sum()),
        "sum_n_actions_without_result": int(df["n_actions_without_result"].sum()),
        "mean_n_results": float(df["n_results"].mean()) if len(df) else 0.0,
        "mean_n_user_messages": (float(df["n_user_messages"].mean())
                                 if len(df) else 0.0),
        "mean_frac_actions_without_result": (
            float(df["frac_actions_without_result"].mean()) if len(df) else 0.0),
    }
    return df, stats


def patch_csv(csv_path, roles_path, actions_path, *, out_path=None,
              n_actions_col="n_actions"):
    """Патчит готовый ``chain_features.csv`` 4 колонками из roles_v2.

    ``actions_path`` — ``features_compact_all.parquet`` (для anti-join).
    Пишет ``out_path`` (или перезаписывает ``csv_path``). Возвращает ``stats``.
    """
    csv_path = Path(csv_path)
    chain_df = pd.read_csv(csv_path)
    if n_actions_col not in chain_df.columns:
        raise ValueError(f"{csv_path}: нет колонки '{n_actions_col}'")
    chain_df["chain_attempt_id"] = chain_df["chain_attempt_id"].astype(str)

    roles_by_chain = load_roles_df(roles_path)
    chain_ids = chain_df["chain_attempt_id"].tolist()
    action_tcids = load_action_tcids_from_parquet(actions_path, chain_ids)

    patched, stats = restore_result_columns(
        chain_df, roles_by_chain, action_tcids, n_actions_col=n_actions_col)
    dest = Path(out_path) if out_path else csv_path
    patched.to_csv(dest, index=False)
    stats["out"] = str(dest)
    return stats

