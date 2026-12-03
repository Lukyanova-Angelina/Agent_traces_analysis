#!/usr/bin/env python3
"""
CPA Фаза 0: построение эпизодов из v_agent_trace_actions.

Один эпизод = последовательные действия с одинаковым (tool_name, obj, step_index).
Граница эпизода: смена tool_name, obj или step_index.

Выход: cpa_episodes.csv — одна строка = один эпизод-кандидат.
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()
DEFAULT_DB_URL = os.environ.get(
    "ATA_DB_URL",
    "postgresql+psycopg2://ata_logs:meow2006@127.0.0.1:5432/ata_logs_import",
)


# ─── SQL ───
ACTIONS_SQL_TEMPLATE = """
    SELECT
      chain_attempt_id,
      step_attempt_id,
      step_index,
      event_order,
      action,
      arguments,
      tool_call_id,
      action_status,
      action_block_index,
      agent_session_key,
      trace_stream_id
    FROM v_agent_trace_actions
    WHERE action IS NOT NULL
      AND chain_attempt_id IN (/*IDS*/)
    ORDER BY chain_attempt_id,
             step_index,
             trace_stream_id,
             event_order,
             action_block_index
"""


def build_in_sql_literal(template: str, ids: list[str]) -> str:
    if not ids:
        return template.replace("/*IDS*/", "NULL")
    quoted = ", ".join("'" + str(u).replace("'", "''") + "'" for u in ids)
    return template.replace("/*IDS*/", quoted)


# ─── helpers (те же, что в graphectory_pipeline.py) ───
def parse_args(s):
    if s is None or s == "" or (isinstance(s, float) and np.isnan(s)):
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _canon_path(p):
    if not isinstance(p, str):
        return None
    p = p.strip()
    if "/workspace/" in p:
        p = p.rsplit("/workspace/", 1)[-1]
    return p or None


def extract_object(a):
    """Канонический объект действия — тот же, что в графе."""
    if not isinstance(a, dict):
        return None
    for k in ("file_path", "filePath", "filepath", "file", "filename",
              "path", "target"):
        v = a.get(k)
        if isinstance(v, str) and v:
            return f"file:{_canon_path(v)}"
    cmd = a.get("command")
    if isinstance(cmd, str) and cmd:
        words = cmd.strip().split()[:2]
        return f"cmd:{' '.join(words)}"
    if isinstance(cmd, list) and cmd:
        sub = str(cmd[0]) if cmd else ""
        tgt = _canon_path(cmd[1]) if len(cmd) > 1 and isinstance(cmd[1], str) else ""
        return f"cmd:{sub}:{tgt}"
    if isinstance(a.get("url"), str) and a["url"]:
        return f"url:{_canon_path(a['url'])}"
    for k in ("query", "pattern", "sheet_name"):
        v = a.get(k)
        if isinstance(v, str) and v:
            return f"{k}:{v}"
    return None


# ─── построение эпизодов ───
def _sort_key(r):
    return (
        r["step_index"] if r["step_index"] is not None else -1,
        r["trace_stream_id"] or "",
        r["event_order"] if r["event_order"] is not None else -1,
        int(r["action_block_index"]) if r["action_block_index"] is not None else 0,
    )


def build_episodes(actions):
    """
    Один эпизод = подряд идущие actions с одинаковым (tool_name, obj, step_index).
    Границы: смена tool_name || смена obj || смена step_index.
    """
    if not actions:
        return []

    sorted_actions = sorted(actions, key=_sort_key)
    episodes = []
    current = None

    for a in sorted_actions:
        args = parse_args(a["arguments_json"])
        obj = extract_object(args)
        tool = a["action"]
        step = a["step_index"]

        if current is None:
            current = {
                "tool_name": tool, "obj": obj, "step_index": step,
                "actions": [a],
            }
            continue

        same_tool = tool == current["tool_name"]
        same_obj = obj == current["obj"]
        same_step = step == current["step_index"]

        if same_tool and same_obj and same_step:
            current["actions"].append(a)
        else:
            episodes.append(current)
            current = {
                "tool_name": tool, "obj": obj, "step_index": step,
                "actions": [a],
            }

    if current is not None:
        episodes.append(current)
    return episodes


def summarize_episode(ep, ep_idx, chain_id, harness, model):
    """Строка для CSV."""
    actions = ep["actions"]
    n = len(actions)

    first = actions[0]
    last = actions[-1]

    # sample arguments из первого действия (300 символов)
    sample_args = (first["arguments_json"] or "")[:300]
    if len(first["arguments_json"] or "") > 300:
        sample_args += "..."

    # сколько уникальных аргументов внутри эпизода
    unique_args = len(set((a["arguments_json"] or "")[:200] for a in actions))

    # статусы (сжато)
    status_set = sorted(set(str(a["action_status"] or "unknown")
                            for a in actions))
    statuses = "|".join(status_set)

    # все tool_names внутри эпизода (по идее один, но фиксируем)
    tool_names_inside = sorted(set(a["action"] for a in actions))

    return {
        "chain_attempt_id": chain_id,
        "harness": harness,
        "model_identifier": model,
        "episode_id": ep_idx,
        "step_index": ep["step_index"],
        "n_actions": n,
        "tool_name": ep["tool_name"],
        "obj": ep["obj"] or "",
        "event_order_first": first["event_order"],
        "event_order_last": last["event_order"],
        "statuses": statuses,
        "unique_args": unique_args,
        "sample_args": sample_args,
        "tools_inside": "|".join(tool_names_inside),
    }


# ─── main ───
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=DEFAULT_DB_URL)
    ap.add_argument("--chains-csv", default="chain_features_full.csv",
                    help="откуда взять список chain_attempt_id и метаданные")
    ap.add_argument("--out", default="cpa_episodes.csv")
    ap.add_argument("--limit-chains", type=int, default=None)
    ap.add_argument("--chunk", type=int, default=500)
    args = ap.parse_args()

    # загрузка метаданных цепочек (y = harness, model)
    print(f"[load] {args.chains_csv}")
    chains_df = pd.read_csv(args.chains_csv,
                            usecols=["chain_attempt_id", "harness",
                                     "model_identifier", "n_actions"])
    chains_df = chains_df[chains_df["n_actions"].notna() & (chains_df["n_actions"] > 0)].copy()
    if args.limit_chains:
        chains_df = chains_df.head(args.limit_chains)
    print(f"[chains] {len(chains_df)} цепочек с actions")

    meta = {row["chain_attempt_id"]: (row["harness"], row["model_identifier"])
            for _, row in chains_df.iterrows()}
    chain_ids = list(meta.keys())

    # загрузка actions
    engine = create_engine(args.db_url)
    all_episodes = []

    for start in range(0, len(chain_ids), args.chunk):
        chunk = chain_ids[start:start + args.chunk]
        print(f"[chunk {start // args.chunk + 1}] {len(chunk)} chains...")

        sql = build_in_sql_literal(ACTIONS_SQL_TEMPLATE, chunk)
        df = pd.read_sql(text(sql), engine)

        if not df.empty:
            df["chain_attempt_id"] = df["chain_attempt_id"].astype(str)
            df["step_attempt_id"] = df["step_attempt_id"].astype(str)
            df["trace_stream_id"] = df["trace_stream_id"].astype(str)

            # arguments может прийти как dict (jsonb) или str — нормализуем в str
            df["arguments_json"] = df["arguments"].apply(
                lambda v: json.dumps(v) if isinstance(v, (dict, list)) else str(v)
            )
        a_by_chain = defaultdict(list)
        for r in df.to_dict("records"):
            a_by_chain[r["chain_attempt_id"]].append(r)

        for cid in chunk:
            acts = a_by_chain.get(cid, [])
            if not acts:
                continue
            harness, model = meta[cid]
            episodes = build_episodes(acts)
            for i, ep in enumerate(episodes):
                all_episodes.append(summarize_episode(ep, i, cid, harness, model))

    engine.dispose()

    ep_df = pd.DataFrame(all_episodes)
    ep_df.to_csv(args.out, index=False, encoding="utf-8")

    print(f"\n[done] {len(ep_df)} эпизодов → {args.out}")
    if len(ep_df) == 0:
        return

    # Статистика
    print(f"\n=== Эпизодов на цепочку ===")
    print(ep_df.groupby("chain_attempt_id").size().describe().round(2))

    print(f"\n=== Распределение n_actions в эпизоде ===")
    print(ep_df["n_actions"].describe().round(2))
    print(f"  одиночных (n=1):     {(ep_df['n_actions'] == 1).sum()} "
          f"({100 * (ep_df['n_actions'] == 1).mean():.1f}%)")
    print(f"  длинных (n>5):       {(ep_df['n_actions'] > 5).sum()} "
          f"({100 * (ep_df['n_actions'] > 5).mean():.1f}%)")

    print(f"\n=== Топ-30 tool_name в эпизодах ===")
    print(ep_df["tool_name"].value_counts().head(30).to_string())

    print(f"\n=== Топ-20 (tool_name, obj) ===")
    print(ep_df.groupby(["tool_name", "obj"]).size()
          .sort_values(ascending=False).head(20).to_string())

    print(f"\n=== Доля эпизодов без obj (универсальные вызовы) ===")
    no_obj = (ep_df["obj"] == "").sum()
    print(f"  {no_obj} ({100 * no_obj / len(ep_df):.1f}%)")

    print(f"\n=== Уникальных (tool_name, obj) пар ===")
    print(f"  {ep_df.groupby(['tool_name', 'obj']).ngroups}")

    print(f"\n=== Эпизодов по harness ===")
    print(ep_df.groupby("harness").size().to_string())


if __name__ == "__main__":
    main()