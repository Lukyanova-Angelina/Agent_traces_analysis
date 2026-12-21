#!/usr/bin/env python3
"""
Graphectory pipeline v3 — исправлена ошибка UUID IN + восстановлены отступы.

Ключевые изменения v3:
  - build_in_sql_literal: UUID-литералы в SQL вместо bindparam(expanding=True).
    UUID берутся из БД, поэтому безопасно подставлять как литералы.
  - Пофикшено n_cycles = 0 внутри цикла (было NameError при пустом edges).
  - Восстановлены отступы в extract_metrics (блок pairs/obj_counts
    всегда выполняется, не только в else-ветке --no-full).

Что делает:
  1. Читает v_chain_attempts (y = harness + model_identifier)
  2. Чанками тянет v_agent_trace_actions (+ опц. v_agent_trace_full)
  3. Строит nx.MultiDiGraph для каждой цепочки
  4. Извлекает ~45 структурных метрик (включая revisited-объекты)
  5. Пишет chain_features.csv построчно (прерывание + --resume)
"""
import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import networkx as nx
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# ─── единый источник истины по таксономии мыслей ───
# graphectory импортирует ту же классификацию, что и taxonomy.py, чтобы признаки
# графа и thoughts_with_taxonomy.csv не расходились: 6 типов (Reflecting,
# Planning, Reasoning, Verification, Completion, Other) + служебный Empty.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from taxonomy import (  # noqa: E402
    _extract_text, _strip_service_text, classify_thought,
    is_meaningful_text, canon_content_for_hash, dedup_thoughts,
)
# ─── фаза 5a: parquet-источники (actions/thoughts/metadata) ───
from parquet_source import (  # noqa: E402
    load_actions_df, load_metadata_df, load_thoughts_df, to_bool,
)
# ─── фаза 5b-fix: восстановление 4 колонок из агрегатов roles_v2 ───
from roles_patch import (  # noqa: E402
    action_tool_call_ids_by_chain, load_roles_df, restore_result_columns,
)


load_dotenv()
DEFAULT_DB_URL = os.environ.get(
    "ATA_DB_URL",
    "postgresql+psycopg2://ata_logs:meow2006@127.0.0.1:5432/ata_logs_import",
)


# ─── колонки результирующего CSV ───
FIELDS = [
    "chain_attempt_id", "harness", "model_identifier", "status",
    "n_nodes", "n_edges", "n_actions", "n_results", "n_thoughts",
    "n_unique_tools",
    "n_errors", "n_running", "n_success", "n_other_status",
    "frac_errors", "frac_running", "frac_success",
    "n_actions_without_result", "frac_actions_without_result",
    "n_repeat_pairs", "n_repeat_excess", "longest_same_tool_run",
    "n_objects", "n_objects_revisited", "max_actions_per_object",
    "n_same_object_edges", "frac_revisited_actions", "n_cycles",
    "graph_depth", "branching_mean", "branching_max",
    "n_parallel_blocks", "n_sessions", "n_step_switches",
    "transition_entropy",
    "frac_X", "frac_E", "frac_P", "frac_V", "n_other_tools",

    # ─── v4: XEPV-последовательности ───
    "xepv_sequence", "xepv_hash", "xepv_len",
    "n_xepv_bigrams", "xepv_entropy_bigram",
    "frac_E_to_V", "frac_V_to_E", "frac_X_to_E", "frac_E_to_X",
    "frac_X_to_P", "frac_P_to_E", "frac_E_to_E",

    # ─── v4: execution chains (2608.06909) ───
    "n_execution_chains", "longest_execution_chain", "avg_execution_chain_length",

    # ─── v4: component schema (2608.06909) ───
    "n_user_messages", "n_assistant_messages",
    "n_planning_thoughts", "n_reflexive_thoughts", "n_reasoning_thoughts",
    "n_verification_thoughts", "n_completion_thoughts", "n_other_thoughts",
    "frac_planning_thoughts", "frac_reasoning_thoughts",
    "frac_verification_thoughts", "frac_completion_thoughts",

    "expected_step_count", "completed_step_count", "chain_completed_fraction",
    "full_pass", "task_score",
]


# ─── SQL ───
CHAIN_SQL = """
    SELECT
      chain_attempt_id::text AS chain_attempt_id,
      harness, model_identifier, status,
      full_pass, task_score, chain_completed_fraction,
      expected_step_count, completed_step_count,
      end_to_end_seconds, input_tokens, output_tokens, total_tokens
    FROM v_chain_attempts
    WHERE valid_for_scoring IS TRUE
      AND model_identifier IS NOT NULL
      AND harness IS NOT NULL
    ORDER BY chain_attempt_id
"""

ACTIONS_SQL_TEMPLATE = """
    SELECT
      chain_attempt_id::text AS chain_attempt_id,
      step_attempt_id::text AS step_attempt_id,
      step_index, event_order, action,
      arguments::text AS arguments_json,
      tool_call_id, action_status, action_block_index,
      agent_session_key, trace_stream_id::text AS trace_stream_id
    FROM v_agent_trace_actions
    WHERE action IS NOT NULL
      AND chain_attempt_id IN (/*IDS*/)
"""

FULL_SQL_TEMPLATE = """
    SELECT
      chain_attempt_id::text AS chain_attempt_id,
      step_attempt_id::text AS step_attempt_id,
      step_index, event_order, stream_kind, event_type, role,
      tool_name, tool_call_id,
      content::text AS content_json,
      trace_stream_id::text AS trace_stream_id,
      native_agent_session_key AS agent_session_key
    FROM v_agent_trace_full
    WHERE role IN ('tool', 'assistant', 'user')   -- ← добавили 'user'
      AND chain_attempt_id IN (/*IDS*/)
"""


# ─── диагностика пропущенных цепочек (не глотать исключения молча) ───
# Одна строка на исключение при обработке цепочки; файл перезаписывается каждый
# прогон (не append), чтобы между запусками не копился мусор.
SKIP_FIELDS = ["chain_attempt_id", "error_type", "error_message", "occurred_at"]
DEFAULT_SKIPS_OUT = "data/processed/graph_skips.csv"
SKIP_REASONS_TOP = 5


def build_in_sql_literal(base_sql: str, id_list: list[str]) -> str:
    """
    Подставляет UUID-строки в SQL как литералы: 'uuid1', 'uuid2', ...

    Безопасно, потому что id_list получен из БД (валидные UUID).
    Решает проблему sqlalchemy.exc.ArgumentError (f405) при
    bindparam(expanding=True) + UUID в psycopg2.
    """
    if not id_list:
        # заведомо ложное условие, чтобы запрос вернул 0 строк
        return base_sql.replace("/*IDS*/", "NULL")
    quoted = ", ".join(
        "'" + str(uid).replace("'", "''") + "'" for uid in id_list
    )
    return base_sql.replace("/*IDS*/", quoted)


# ─── helpers: arguments ───
def parse_args(s):
    if s is None or s == "" or (isinstance(s, float) and np.isnan(s)):
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _get_command(a):
    """Команда из аргументов: command / cmd / script (строка или argv-список)."""
    if not isinstance(a, dict):
        return None
    for k in ("command", "cmd", "script"):
        v = a.get(k)
        if isinstance(v, (str, list)) and v:
            return v
    return None


def _canon_path(p):
    """Убрать /workspace/ и /workspaces/.../workspace/ — оставить относительный путь."""
    if not isinstance(p, str):
        return None
    p = p.strip()
    if "/workspace/" in p:
        p = p.rsplit("/workspace/", 1)[-1]
    return p or None


def extract_object(a):
    """Канонический 'объект' действия для same_object-рёбер и revisited-метрик."""
    if not isinstance(a, dict):
        return None

    # 1) файл — все реальные варианты ключей (read/filePath, excel/filepath, write/path)
    for k in ("file_path", "filePath", "filepath", "file", "filename",
              "path", "target"):
        v = a.get(k)
        if isinstance(v, str) and v:
            return f"file:{_canon_path(v)}"

    # 2) command/cmd/script — строка (bash) или список (office_officecli)
    cmd = _get_command(a)
    if isinstance(cmd, str) and cmd:
        words = cmd.strip().split()[:2]
        return f"cmd:{' '.join(words)}"
    if isinstance(cmd, list) and cmd:
        sub = str(cmd[0]) if cmd else ""
        tgt = _canon_path(cmd[1]) if len(cmd) > 1 and isinstance(cmd[1], str) else ""
        return f"cmd:{sub}:{tgt}"

    # 3) url
    if isinstance(a.get("url"), str) and a["url"]:
        return f"url:{_canon_path(a['url'])}"

    # 4) query/pattern/sheet
    for k in ("query", "pattern", "sheet_name"):
        v = a.get(k)
        if isinstance(v, str) and v:
            return f"{k}:{v}"

    return None


# ─── helpers: status ───
# Маппинг статусов parquet-пути: значения берутся из actions_json (поле outcome,
# см. ACTIONS_JSON_SCHEMA.md) — confirmed_success / confirmed_error / unknown.
# Без этой таблицы parquet-прогон оставлял n_errors/n_success вырожденными в 0
# (ни одно значение не совпадало со «старым» словарём completed/ok/...).
_STATUS_MAP = {
    "confirmed_success": "success",
    "confirmed_error": "error",
    "unknown": "other",        # «не подтверждено» — как и раньше
    "running": "other",        # незавершённый запрос
    "pending": "other",
    "started": "other",
    "in_progress": "other",
}


def classify_status(s):
    """Статус действия → ``success`` / ``error`` / ``other`` (parquet-значения)."""
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return "unknown"
    return _STATUS_MAP.get(str(s).lower().strip(), "other")


# ─── XEPV-группы ───
_X_PREFIXES = ("read", "glob", "grep", "list", "search", "get", "view",
               "fetch", "cat", "ls", "browse", "navigate", "snapshot",
               "query", "inspect", "peek", "session_search", "session_status",
               "sessions_history", "memory_get", "memory_search", "tree_read",
               "vcs_diff", "vcs_status", "web_fetch", "web_search",
               "ocr_pdf", "vision_analyze", "view_image", "file_fetch")
_X_EXACT = {"excel_read_data_from_excel", "excel_get_workbook_metadata",
            "excel_get_merged_cells", "docx_inspect_document",
            "docx_read_table", "docx_read_text", "browser_navigate",
            "browser_snapshot", "question"}

_E_PREFIXES = ("write", "edit", "bash", "exec", "run", "terminal", "install",
               "apply", "patch", "create", "format", "copy", "delete",
               "insert", "rename", "move", "send", "message", "spawn",
               "video_generate", "canvas", "browser", "gateway", "skill_manage",
               "skill_workshop", "tree_note")
_E_EXACT = {"office_officecli", "excel_write_data_to_excel", "excel_create_workbook",
            "excel_create_worksheet", "excel_format_range", "excel_apply_formula",
            "excel_copy_range", "excel_copy_worksheet", "excel_create_pivot_table",
            "excel_delete_sheet_columns", "excel_delete_sheet_rows",
            "excel_delete_worksheet", "excel_insert_rows", "excel_rename_worksheet",
            "docx_write_document", "send_file", "sessions_send",
            "browser_click", "browser_back"}

_P_PREFIXES = ("plan", "task", "todo", "update_plan", "update_goal",
               "create_goal", "delegate", "subagents", "schedule",
               "sessions_spawn", "sessions_yield", "cron", "wait_task", "skill")
_P_EXACT = {"todowrite", "skills_list", "skill_view"}

_V_PREFIXES = ("pytest", "tsc", "lint", "check", "verify", "test", "validate")
_V_EXACT = {"excel_validate_formula_syntax", "verify_and_record",
            "task_acceptance_review"}


# Shell-инструменты и команды чтения: bash с ls/cat/... — это Retrieval (X).
# Согласовано с taxonomy.refine_by_arguments / refine_v2_by_arguments.
_SHELL_TOOLS = {"bash", "exec", "terminal", "run_command", "run_script",
                "process", "sh", "shell"}
_SHELL_READ_RE = re.compile(r"\b(ls|cat|head|tail|grep|find|pwd|sed|awk|wc|tree)\b")


def tool_to_group(t, command=None):
    if not t:
        return "other"
    tl = str(t).lower()
    if tl in _V_EXACT or any(tl.startswith(p) for p in _V_PREFIXES):
        return "V"
    if tl in _P_EXACT or any(tl.startswith(p) for p in _P_PREFIXES):
        return "P"
    # shell-вызов с командой чтения (command/cmd/script) → X, а не E
    if command and tl in _SHELL_TOOLS and _SHELL_READ_RE.search(str(command).lower()):
        return "X"
    if tl in _E_EXACT or any(tl.startswith(p) for p in _E_PREFIXES):
        return "E"
    if tl in _X_EXACT or any(tl.startswith(p) for p in _X_PREFIXES):
        return "X"
    return "other"


# ─── построение графа ───
def _node_sort_key(r):
    return (
        r["step_index"] if r["step_index"] is not None else -1,
        r["trace_stream_id"] or "",
        r["event_order"] if r["event_order"] is not None else -1,
        int(r["action_block_index"]) if r["action_block_index"] is not None else 0,
    )

# ─── v4: классификация мыслей (единый источник — taxonomy.py) ───
def _thought_type_of(content_json):
    """
    Тип мысли по content через таксономию из taxonomy.py (единый источник).

    content_json — проекция jsonb (`content::text`). Текст извлекается
    `_extract_text` (только текстовые блоки; tool_use-only / не-текстовый
    content → ""), затем `_strip_service_text` убирает служебные токены
    (NO_REPLY / MEDIA:* / <unk> / <|...|>) в "" (→ Empty, не Other), и
    `classify_thought` возвращает тип: Reflecting, Planning, Reasoning,
    Verification, Completion, Other либо Empty. Своих keywords у графа нет —
    чтобы признаки совпадали с thoughts_with_taxonomy.csv.

    Пустые и короткие (<6 символов после strip()) и служебные тексты → "Empty":
    так же, как taxonomy.run_thoughts_pipeline отсекает их ДО классификации через
    единую is_meaningful_text (один порог и один набор служебных токенов на граф
    и taxonomy). Без этого `classify_thought("...")` вернул бы "Other" и служебные
    пустышки раздували бы n_other_thoughts.
    """
    text = _strip_service_text(_extract_text(content_json))
    if not is_meaningful_text(text):
        return "Empty"
    # внутренняя защита classify_thought остаётся: пустая/короткая строка → Empty
    return classify_thought(text)["thought_type"]


# ─── v4: XEPV-последовательности (point 1) ───
def xepv_sequence_features(tools_ordered, commands=None):
    """tools_ordered: имена инструментов в порядке (step, stream, event, block).
    commands: параллельный список команд (shell+чтение → X); None — без уточнения."""
    import hashlib
    if commands is None:
        commands = [None] * len(tools_ordered)
    seq = [tool_to_group(t, c) for t, c in zip(tools_ordered, commands)]
    seq_str = "".join(seq)
    seq_hash = hashlib.md5(seq_str.encode()).hexdigest()[:12] if seq_str else None

    bigrams = Counter(zip(seq, seq[1:]))
    total_bg = sum(bigrams.values())

    def _bfrac(a, b):
        return bigrams.get((a, b), 0) / total_bg if total_bg else 0.0

    if total_bg:
        arr = np.array(list(bigrams.values()), dtype=float) / total_bg
        xepv_ent = float(-np.sum(arr * np.log2(arr + 1e-12)))
    else:
        xepv_ent = 0.0

    return {
        "xepv_sequence": seq_str[:200],
        "xepv_hash": seq_hash,
        "xepv_len": len(seq),
        "n_xepv_bigrams": len(bigrams),
        "xepv_entropy_bigram": xepv_ent,
        "frac_E_to_V": _bfrac("E", "V"),
        "frac_V_to_E": _bfrac("V", "E"),
        "frac_X_to_E": _bfrac("X", "E"),
        "frac_E_to_X": _bfrac("E", "X"),
        "frac_X_to_P": _bfrac("X", "P"),
        "frac_P_to_E": _bfrac("P", "E"),
        "frac_E_to_E": _bfrac("E", "E"),
    }


# ─── v4: execution chains (point 4) ───
def execution_chain_metrics(g):
    """Цепочки = компоненты связности в подграфе same_object + retry рёбер."""
    chain_g = nx.DiGraph()
    for u, v, d in g.edges(data=True):
        if d["kind"] in ("same_object", "retry"):
            chain_g.add_edge(u, v)

    if chain_g.number_of_nodes() == 0:
        return {
            "n_execution_chains": 0,
            "longest_execution_chain": 0,
            "avg_execution_chain_length": 0.0,
        }

    comps = list(nx.connected_components(chain_g.to_undirected()))
    sizes = [len(c) for c in comps]
    n_chains = len(comps)
    avg_len = sum(sizes) / len(sizes) if sizes else 0.0

    longest = 0
    try:
        order = list(nx.topological_sort(chain_g))
        dist = {n: 0 for n in chain_g.nodes()}
        for u in order:
            for v in chain_g.successors(u):
                if dist[u] + 1 > dist[v]:
                    dist[v] = dist[u] + 1
        longest = max(dist.values()) if dist else 0
    except nx.NetworkXUnfeasible:
        longest = max(sizes) - 1 if sizes else 0

    return {
        "n_execution_chains": int(n_chains),
        "longest_execution_chain": int(longest),
        "avg_execution_chain_length": float(avg_len),
    }
def build_graph(action_rows, full_rows=None, include_thoughts=False):
    g = nx.MultiDiGraph()
    a = sorted(action_rows, key=_node_sort_key)

    action_nodes = []
    prev, prev_key = None, None
    for r in a:
        bidx = int(r["action_block_index"]) if r["action_block_index"] is not None else 0
        nid = f"act::{r['trace_stream_id']}::{r['event_order']}::{bidx}"
        args = parse_args(r["arguments_json"])
        g.add_node(
            nid, kind="action",
            tool_name=r["action"], tool_call_id=r["tool_call_id"],
            status=classify_status(r["action_status"]),
            step_index=r["step_index"],
            step_attempt_id=r["step_attempt_id"],
            event_order=r["event_order"],
            block_index=bidx, session=r["agent_session_key"],
            args=args, obj=extract_object(args),
        )
        action_nodes.append(nid)

        k = _node_sort_key(r)
        if prev is not None:
            step_p, stream_p, eo_p, _ = prev_key
            step_c, stream_c, eo_c, _ = k
            if (step_c, stream_c) != (step_p, stream_p):
                g.add_edge(prev, nid, kind="cross_stream")
            elif eo_c > eo_p:
                g.add_edge(prev, nid, kind="next")
            else:
                g.add_edge(prev, nid, kind="parallel")
        prev, prev_key = nid, k

    # ─── step_index: плотный ранг step_attempt_id в пределах цепочки ───
    # В actions_json нет step_index (ТЗ кладёт None). Восстанавливаем его как
    # dense rank(step_attempt_id) в порядке появления шага в отсортированной
    # последовательности действий (action_nodes уже отсортирован по
    # _node_sort_key). Рёбра next/parallel/cross_stream построены выше и от
    # этого значения не зависят.
    _step_rank: dict = {}
    for n in action_nodes:
        sid = g.nodes[n].get("step_attempt_id")
        if sid not in _step_rank:
            _step_rank[sid] = len(_step_rank) + 1
        g.nodes[n]["step_index"] = _step_rank[sid]

    if full_rows:
        # дедуп results по (step_attempt_id, tool_call_id), приоритет native > tool_trace > bridge
        results = {}
        for r in full_rows:
            if r["role"] != "tool" or r["tool_call_id"] is None:
                continue
            key = (r["step_attempt_id"], r["tool_call_id"])
            prio = {"native": 0, "tool_trace": 1, "bridge": 2}.get(r["stream_kind"], 99)
            if key not in results or prio < results[key][0]:
                results[key] = (prio, r)

        action_by_call = {}
        for an in action_nodes:
            tc = g.nodes[an].get("tool_call_id")
            if tc and tc not in action_by_call:
                action_by_call[tc] = an

        for _, r in results.values():
            nid = f"res::{r['trace_stream_id']}::{r['event_order']}::{r['tool_call_id']}"
            g.add_node(nid, kind="result",
                       tool_call_id=r["tool_call_id"],
                       event_order=r["event_order"],
                       step_index=r["step_index"],
                       content=r["content_json"])
            an = action_by_call.get(r["tool_call_id"])
            if an is not None:
                g.add_edge(an, nid, kind="call_result")

        if include_thoughts:
            seen = set()
            for r in sorted(full_rows,
                            key=lambda x: (x["step_attempt_id"] or "", x["event_order"])):
                if r["role"] != "assistant":
                    continue
                key = (r["step_attempt_id"], r["event_order"])
                if key in seen:
                    continue
                seen.add(key)
                nid = f"tht::{r['trace_stream_id']}::{r['event_order']}"
                g.add_node(nid, kind="thought",
                           event_order=r["event_order"],
                           step_index=r["step_index"],
                           content=r["content_json"])
                for an in action_nodes:
                    if g.nodes[an]["event_order"] >= r["event_order"]:
                        g.add_edge(nid, an, kind="thought_leads_to")
                        break

    # same_object рёбра (только вперёд по времени)
    by_obj = defaultdict(list)
    for n in action_nodes:
        o = g.nodes[n].get("obj")
        if o:
            by_obj[o].append(n)
    for o, ns in by_obj.items():
        for i in range(len(ns) - 1):
            g.add_edge(ns[i], ns[i + 1], kind="same_object", obj=o)

    # retry рёбра (тот же tool+args после error)
    for i, n in enumerate(action_nodes):
        if g.nodes[n]["status"] != "error":
            continue
        for m in action_nodes[i + 1:]:
            if (g.nodes[m]["tool_name"] == g.nodes[n]["tool_name"]
                    and g.nodes[m]["args"] == g.nodes[n]["args"]):
                g.add_edge(n, m, kind="retry")
                break

        # ─── v4: component schema (роли + классификация мыслей) ───
    if full_rows:
        # Дедуп мыслей — единый хелпер taxonomy.dedup_thoughts (как в taxonomy.py):
        # ключ (chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content))),
        # приоритет потока native > tool_trace > bridge. Проекцию content::text
        # (content_json) переименовываем в content, чтобы хелпер был общим.
        rows_df = pd.DataFrame(full_rows).rename(columns={"content_json": "content"})
        rows_df = dedup_thoughts(rows_df, role="assistant")
        # Дедуп user-сообщений тем же ключом (роль user) — прежнее поведение n_user.
        rows_df = dedup_thoughts(rows_df, role="user")
        n_user = int((rows_df["role"] == "user").sum())
        thoughts = rows_df[rows_df["role"] == "assistant"]
        n_assist = int(len(thoughts))
        n_plan = n_refl = n_reason = n_verif = n_comp = n_oth = 0
        for _, r in thoughts.iterrows():
            # тип — через taxonomy.py; Empty (пустой/короткий текст <6 симв.,
            # служебный токен NO_REPLY/MEDIA или tool_use-only) мыслью не
            # считается и ни в один из n_*_thoughts не входит
            tt = _thought_type_of(r["content"])
            if tt == "Planning":
                n_plan += 1
            elif tt == "Reflecting":
                n_refl += 1
            elif tt == "Reasoning":
                n_reason += 1
            elif tt == "Verification":
                n_verif += 1
            elif tt == "Completion":
                n_comp += 1
            elif tt == "Other":
                n_oth += 1
        g.graph["n_user_messages"] = n_user
        g.graph["n_assistant_messages"] = n_assist
        g.graph["n_planning_thoughts"] = n_plan
        g.graph["n_reflexive_thoughts"] = n_refl
        g.graph["n_reasoning_thoughts"] = n_reason
        g.graph["n_verification_thoughts"] = n_verif
        g.graph["n_completion_thoughts"] = n_comp
        g.graph["n_other_thoughts"] = n_oth
    else:
        for k in ("n_user_messages", "n_assistant_messages",
                  "n_planning_thoughts", "n_reflexive_thoughts",
                  "n_reasoning_thoughts", "n_verification_thoughts",
                  "n_completion_thoughts", "n_other_thoughts"):
            g.graph[k] = None

    return g


# ─── метрики ───
def _longest_path_edges(dg):
    """Длина самого длинного пути в рёбрах через топологическую сортировку."""
    if dg.number_of_edges() == 0:
        return 0
    try:
        order = list(nx.topological_sort(dg))
    except nx.NetworkXUnfeasible:
        return 0
    dist = {n: 0 for n in dg.nodes()}
    for u in order:
        for v in dg.successors(u):
            if dist[u] + 1 > dist[v]:
                dist[v] = dist[u] + 1
    return max(dist.values()) if dist else 0


def _frac_thoughts(g, key):
    """Доля мыслей типа key от всех реплик ассистента (n_assistant_messages)."""
    n = g.graph.get("n_assistant_messages")
    v = g.graph.get(key)
    if not n or v is None:
        return None
    return v / n


def extract_metrics(g, chain, has_full=False):
    nodes = list(g.nodes(data=True))
    edges = list(g.edges(data=True))
    kinds = Counter(d["kind"] for _, d in nodes)

    # ─── сначала actions/tools, потом всё, что от них зависит ───
    actions = [d for _, d in nodes if d["kind"] == "action"]
    tools = [d["tool_name"] for d in actions]
    commands = [_get_command(d.get("args")) for d in actions]
    n_actions = len(actions)
    denom = n_actions if n_actions else 1

    # ─── v4: execution chains ───
    exec_metrics = execution_chain_metrics(g)

    # ─── v4: XEPV-последовательности ───
    xepv_feats = xepv_sequence_features(tools, commands)

    # статусы
    status_cnt = Counter(d["status"] for d in actions)
    n_err = status_cnt.get("error", 0)
    n_run = status_cnt.get("running", 0)
    n_ok = status_cnt.get("success", 0)
    n_oth = sum(v for k, v in status_cnt.items()
                if k not in ("error", "running", "success", "unknown"))

    # ---- зависимые от --full ----
    if has_full:
        call_with_result = {g.nodes[u].get("tool_call_id")
                            for u, _, d in edges if d["kind"] == "call_result"}
        no_result = sum(1 for d in actions
                        if d["tool_call_id"] and d["tool_call_id"] not in call_with_result)
        frac_no_result = no_result / denom
    else:
        no_result = None
        frac_no_result = None

    # ---- объекты и повторные визиты ----
    pairs = Counter((d["tool_name"], d["obj"]) for d in actions if d["obj"])
    n_repeat_pairs = sum(1 for c in pairs.values() if c > 1)
    n_repeat_excess = sum(c - 1 for c in pairs.values() if c > 1)

    obj_counts = Counter(d["obj"] for d in actions if d.get("obj"))
    n_objects = len(obj_counts)
    n_objects_revisited = sum(1 for c in obj_counts.values() if c > 1)
    max_actions_per_object = max(obj_counts.values()) if obj_counts else 0
    actions_revisiting = sum(c - 1 for c in obj_counts.values() if c > 1)
    frac_revisited_actions = actions_revisiting / n_actions if n_actions else 0.0
    n_same_object_edges = sum(1 for _, _, d in edges if d["kind"] == "same_object")

    # ---- серии одинаковых инструментов ----
    longest = cur = 0
    prev_t = None
    for t in tools:
        cur = cur + 1 if t == prev_t else 1
        prev_t = t
        longest = max(longest, cur)

    # ---- параллельные блоки и сессии/шаги ----
    eo_cnt = Counter((d["step_index"], d["event_order"]) for d in actions)
    n_parallel = sum(1 for c in eo_cnt.values() if c > 1)

    sessions = {d["session"] for d in actions if d["session"]}
    # n_step_switches := uniq(step_attempt_id) - 1 в пределах цепочки (ТЗ).
    # В parquet-действиях step_index отсутствует, поэтому шаг считаем по
    # step_attempt_id (в БД step_index — та же плотная нумерация шагов).
    n_step_sw = len({d.get("step_attempt_id") for d in actions}) - 1

    # ---- depth/branching ----
    ng = nx.DiGraph()
    for u, v, d in edges:
        if d["kind"] in ("next", "cross_stream", "thought_leads_to"):
            ng.add_edge(u, v)

    depth = _longest_path_edges(ng)
    if ng.number_of_edges() > 0:
        out_deg = [dd for _, dd in ng.out_degree()]
        b_mean = float(np.mean(out_deg)) if out_deg else 0.0
        b_max = int(max(out_deg)) if out_deg else 0
    else:
        b_mean, b_max = 0.0, 0

    # ---- n_cycles ----
    g_proj = nx.DiGraph()
    for u, v, _d in edges:
        g_proj.add_edge(u, v)
    n_cycles = 0
    try:
        n_cycles = len(list(nx.simple_cycles(g_proj, length_bound=3)))
    except Exception:
        n_cycles = 0

    # ---- энтропия переходов ----
    trans = Counter()
    for u, v, d in edges:
        if d["kind"] in ("next", "cross_stream"):
            trans[(g.nodes[u]["tool_name"], g.nodes[v]["tool_name"])] += 1
    tot = sum(trans.values())
    if tot:
        arr = np.array(list(trans.values()), dtype=float) / tot
        ent = float(-np.sum(arr * np.log2(arr + 1e-12)))
    else:
        ent = 0.0

    # ---- XEPV доли ----
    grp = Counter(tool_to_group(t, c) for t, c in zip(tools, commands))

    return {
        "chain_attempt_id": chain["chain_attempt_id"],
        "harness": chain["harness"],
        "model_identifier": chain["model_identifier"],
        "status": chain["status"],
        "n_nodes": g.number_of_nodes(),
        "n_edges": g.number_of_edges(),
        "n_actions": n_actions,
        "n_results": kinds.get("result", 0),
        "n_thoughts": kinds.get("thought", 0),
        "n_unique_tools": len(set(tools)),
        "n_errors": n_err,
        "n_running": n_run,
        "n_success": n_ok,
        "n_other_status": n_oth,
        "frac_errors": n_err / denom,
        "frac_running": n_run / denom,
        "frac_success": n_ok / denom,
        "n_actions_without_result": no_result,
        "frac_actions_without_result": frac_no_result,
        "n_repeat_pairs": n_repeat_pairs,
        "n_repeat_excess": n_repeat_excess,
        "longest_same_tool_run": longest,
        "n_objects": n_objects,
        "n_objects_revisited": n_objects_revisited,
        "max_actions_per_object": max_actions_per_object,
        "n_same_object_edges": n_same_object_edges,
        "frac_revisited_actions": frac_revisited_actions,
        "n_cycles": n_cycles,
        "graph_depth": depth,
        "branching_mean": b_mean,
        "branching_max": b_max,
        "n_parallel_blocks": n_parallel,
        "n_sessions": len(sessions),
        "n_step_switches": n_step_sw,
        "transition_entropy": ent,
        "frac_X": grp.get("X", 0) / denom,
        "frac_E": grp.get("E", 0) / denom,
        "frac_P": grp.get("P", 0) / denom,
        "frac_V": grp.get("V", 0) / denom,
        "n_other_tools": grp.get("other", 0),
        **xepv_feats,
        **exec_metrics,
        "n_user_messages": g.graph.get("n_user_messages"),
        "n_assistant_messages": g.graph.get("n_assistant_messages"),
        "n_planning_thoughts": g.graph.get("n_planning_thoughts"),
        "n_reflexive_thoughts": g.graph.get("n_reflexive_thoughts"),
        "n_reasoning_thoughts": g.graph.get("n_reasoning_thoughts"),
        "n_verification_thoughts": g.graph.get("n_verification_thoughts"),
        "n_completion_thoughts": g.graph.get("n_completion_thoughts"),
        "n_other_thoughts": g.graph.get("n_other_thoughts"),
        "frac_planning_thoughts": _frac_thoughts(g, "n_planning_thoughts"),
        "frac_reasoning_thoughts": _frac_thoughts(g, "n_reasoning_thoughts"),
        "frac_verification_thoughts": _frac_thoughts(g, "n_verification_thoughts"),
        "frac_completion_thoughts": _frac_thoughts(g, "n_completion_thoughts"),
        "expected_step_count": chain["expected_step_count"],
        "completed_step_count": chain["completed_step_count"],
        "chain_completed_fraction": chain["chain_completed_fraction"],
        "end_to_end_seconds": chain["end_to_end_seconds"],
        "input_tokens": chain["input_tokens"],
        "output_tokens": chain["output_tokens"],
        "total_tokens": chain["total_tokens"],
        "full_pass": chain["full_pass"],
        "task_score": chain["task_score"],
    }

def empty_metrics(chain):
    """Строка для цепочки без actions — все графовые признаки NA."""
    meta_keys = {
        "chain_attempt_id", "harness", "model_identifier", "status",
        "expected_step_count", "completed_step_count",
        "chain_completed_fraction", "end_to_end_seconds",
        "input_tokens", "output_tokens", "total_tokens",
        "full_pass", "task_score",
        # v4 — все остальные поля будут None, но метаданные сохраним
    }
    # остальные (не meta) автоматически получат None из первого row = {k: None ...}
    # так что просто убедись, что новые имена НЕ в meta_keys — они сами заполнятся None.
    row = {k: None for k in FIELDS if k not in meta_keys}
    row.update({
        "chain_attempt_id": chain["chain_attempt_id"],
        "harness": chain["harness"],
        "model_identifier": chain["model_identifier"],
        "status": chain["status"],
        "expected_step_count": chain["expected_step_count"],
        "completed_step_count": chain["completed_step_count"],
        "chain_completed_fraction": chain["chain_completed_fraction"],
        "end_to_end_seconds": chain["end_to_end_seconds"],
        "input_tokens": chain["input_tokens"],
        "output_tokens": chain["output_tokens"],
        "total_tokens": chain["total_tokens"],
        "full_pass": chain["full_pass"],
        "task_score": chain["task_score"],
    })
    return row


# ─── I/O ───
def load_done_ids(out_path):
    p = Path(out_path)
    if not p.exists() or p.stat().st_size == 0:
        return set()
    try:
        df = pd.read_csv(out_path, usecols=["chain_attempt_id"], dtype=str)
        return set(df["chain_attempt_id"].dropna())
    except Exception as e:
        print(f"[warn] cannot read {out_path}: {e}", file=sys.stderr)
        return set()


def open_writer(out_path, fresh):
    f = open(out_path, "w" if fresh else "a", newline="", encoding="utf-8")
    w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
    if fresh:
        w.writeheader()
    return f, w


def open_skips_writer(path):
    """Открывает CSV пропусков на ПЕРЕЗАПИСЬ (не append) и сразу пишет заголовок.

    Перезапись гарантирует, что мусор не копится между прогонами. При нуле
    пропусков файл всё равно создаётся (только с заголовком).
    """
    p = Path(path)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "w", newline="", encoding="utf-8")
    w = csv.DictWriter(f, fieldnames=SKIP_FIELDS)
    w.writeheader()
    return f, w


# ─── фаза 5a: parquet-режим ───
def run_parquet_mode(args):
    """Parquet-режим графа: actions/thoughts/metadata из parquet (без БД/.env).

    Требуется ``--thoughts-from`` (иначе все ``n_*_thoughts`` = None — СТОП с
    понятной ошибкой) и ``--metadata-from`` (chains_df). SQL-путь main() при этом
    не выполняется.
    """
    if not args.thoughts_from:
        print(
            "[error] parquet-режим требует --thoughts-from <parquet>: без мыслей "
            "все n_*_thoughts = None (features вырождаются). Задайте --thoughts-from "
            "или уберите parquet-флаги.", file=sys.stderr,
        )
        sys.exit(1)
    if not args.metadata_from:
        print(
            "[error] parquet-режим требует --metadata-from <parquet> (chains_df).",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.overwrite and Path(args.out).exists():
        Path(args.out).unlink()
    fresh = not Path(args.out).exists()

    print(f"[parquet] metadata ← {args.metadata_from}")
    chains_df = load_metadata_df(args.metadata_from)
    chains_df["chain_attempt_id"] = chains_df["chain_attempt_id"].astype(str)

    # ─── фильтр valid_for_scoring (как в SQL-пути CHAIN_SQL) ───
    # В SQL-пути отбор задан в запросе (valid_for_scoring IS TRUE AND
    # model_identifier IS NOT NULL AND harness IS NOT NULL). В parquet-режиме
    # того же набора нет → фильтруем сами, иначе 4 признака X вырождаются
    # (n_results/n_user_messages = 0, frac_actions_without_result = 1.0).
    # Отключается флагом --no-filter-valid.
    if not args.no_filter_valid:
        before = len(chains_df)
        need = ("valid_for_scoring", "model_identifier", "harness")
        if all(c in chains_df.columns for c in need):
            valid = (chains_df["valid_for_scoring"].map(to_bool)
                     .fillna(False).astype(bool))
            mask = (valid
                    & chains_df["model_identifier"].notna()
                    & chains_df["harness"].notna())
            chains_df = chains_df[mask].reset_index(drop=True)
            print(f"[parquet] valid_for_scoring filter: {before} -> {len(chains_df)}",
                  file=sys.stderr)
        else:
            missing = [c for c in need if c not in chains_df.columns]
            print(f"[parquet] WARN: фильтр valid_for_scoring пропущен — "
                  f"нет колонок {missing}", file=sys.stderr)

    print(f"[parquet] chains: {len(chains_df)}")

    if args.offset:
        chains_df = chains_df.iloc[args.offset:]
    limit = args.limit_chains if args.limit_chains else args.limit
    if limit:
        chains_df = chains_df.iloc[:limit]

    if args.dry_run:
        print(f"[dry-run] would process {len(chains_df)} chains")
        return

    done = load_done_ids(args.out) if args.resume else set()
    chains_df = chains_df[~chains_df["chain_attempt_id"].isin(done)]
    print(f"[resume] already done: {len(done)}, todo: {len(chains_df)}")
    if chains_df.empty:
        print("[done] nothing to do")
        return

    chain_ids = chains_df["chain_attempt_id"].tolist()

    # Мысли обязательны → use_full всегда True; --no-full в parquet-режиме игнор.
    use_full = True
    include_thoughts = True
    if args.no_full:
        print("[warn] --no-full игнорируется в parquet-режиме (thoughts обязательны)",
              file=sys.stderr)

    print(f"[parquet] thoughts ← {args.thoughts_from}")
    full_df = load_thoughts_df(args.thoughts_from, chain_ids=chain_ids)
    if not full_df.empty:
        full_df["chain_attempt_id"] = full_df["chain_attempt_id"].astype(str)
    print(f"[parquet] full rows: {len(full_df)}")

    print(f"[parquet] actions ← {args.actions_from}")
    actions_df = load_actions_df(args.actions_from, chain_ids=chain_ids)
    if not actions_df.empty:
        actions_df["chain_attempt_id"] = actions_df["chain_attempt_id"].astype(str)
    print(f"[parquet] actions: {len(actions_df)}")

    a_by_chain = defaultdict(list)
    for r in actions_df.to_dict("records"):
        a_by_chain[r["chain_attempt_id"]].append(r)
    f_by_chain = defaultdict(list)
    for r in full_df.to_dict("records"):
        f_by_chain[r["chain_attempt_id"]].append(r)

    f, writer = open_writer(args.out, fresh=fresh)
    skip_f, skip_writer = open_skips_writer(args.skips_out)
    t0 = time.time()
    n_done = n_empty = n_skipped = 0
    skip_reasons = Counter()

    try:
        for chain in chains_df.to_dict("records"):
            cid = chain["chain_attempt_id"]
            a_rows = a_by_chain.get(cid, [])
            if not a_rows:
                if args.include_empty:
                    writer.writerow(empty_metrics(chain))
                    n_empty += 1
                continue
            f_rows = f_by_chain.get(cid, [])
            try:
                g = build_graph(a_rows, f_rows, include_thoughts=include_thoughts)
                writer.writerow(extract_metrics(g, chain, has_full=use_full))
                n_done += 1
            except Exception as e:  # noqa: BLE001 - не роняем прогон
                n_skipped += 1
                skip_reasons[type(e).__name__] += 1
                skip_writer.writerow({
                    "chain_attempt_id": cid,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                    "occurred_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                })
                print(f"[skip {cid}] {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        try:
            f.flush()
            f.close()
        except Exception:
            pass
        try:
            skip_f.flush()
            skip_f.close()
        except Exception:
            pass

    top_reasons = skip_reasons.most_common(SKIP_REASONS_TOP)
    print(
        f"[skips] total_chains_in={len(chains_df)}, written={n_done}, "
        f"skipped={n_skipped}, empty={n_empty}, skip_reasons={top_reasons} "
        f"→ {args.skips_out}"
    )
    print(f"[done] {n_done} chains + {n_empty} empty → {args.out} "
          f"({time.time() - t0:.1f}s)")

    # ─── фаза 5b-fix: восстановление 4 вырожденных колонок из roles_v2 ───
    # В parquet-режиме граф не видит строк role='tool'/'user', поэтому
    # n_results/n_user_messages = 0, а n_actions_without_result = n_actions,
    # frac_actions_without_result = 1.0. Подставляем агрегаты из roles_v2
    # (см. roles_patch.py); anti-join по tool_call_id — по уже загруженным
    # действиям (actions_df), без повторного чтения parquet.
    if args.roles_from:
        if not Path(args.out).exists():
            print("[roles] WARN: выходной CSV не найден — патч пропущен",
                  file=sys.stderr)
        else:
            print(f"[roles] restore 4 колонок ← {args.roles_from}", file=sys.stderr)
            roles_by_chain = load_roles_df(args.roles_from)
            action_tcids = action_tool_call_ids_by_chain(actions_df)
            chain_df = pd.read_csv(args.out, dtype={"chain_attempt_id": str})
            patched, stats = restore_result_columns(
                chain_df, roles_by_chain, action_tcids)
            patched.to_csv(args.out, index=False)
            print(
                f"[roles] patched {stats['rows']} rows, "
                f"with_roles={stats['with_roles']}, "
                f"mean n_results={stats['mean_n_results']:.2f} (baseline 27.70), "
                f"mean n_user_messages={stats['mean_n_user_messages']:.3f}, "
                f"mean frac_actions_without_result="
                f"{stats['mean_frac_actions_without_result']:.4f} (baseline 0.029)",
                file=sys.stderr,
            )


# ─── main ───
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=DEFAULT_DB_URL)
    ap.add_argument("--out", default="chain_features.csv")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--no-full", action="store_true")
    ap.add_argument("--thoughts", action="store_true")
    ap.add_argument("--include-empty", action="store_true",
                    help="писать цепочки без actions (все граф-метрики = NA)")
    ap.add_argument("--chunk-chains", type=int, default=200)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skips-out", default=DEFAULT_SKIPS_OUT,
                    help="CSV пропущенных цепочек (перезаписывается каждый прогон)")
    # ─── фаза 5a: parquet-источники ───
    ap.add_argument("--actions-from", default=None,
                    help="parquet с действиями (actions_json) вместо v_agent_trace_actions")
    ap.add_argument("--thoughts-from", default=None,
                    help="parquet с мыслями (full_rows) вместо v_agent_trace_full")
    ap.add_argument("--metadata-from", default=None,
                    help="parquet с метаданными (chains_df) вместо v_chain_attempts")
    ap.add_argument("--limit-chains", type=int, default=None,
                    help="ограничить число chains (smoke)")
    ap.add_argument("--no-filter-valid", action="store_true",
                    help="parquet-режим: НЕ фильтровать valid_for_scoring "
                         "(по умолчанию фильтр включён, как в SQL-пути)")
    ap.add_argument("--roles-from", default=None,
                    help="parquet агрегатов ролей (roles_v2): после прогона "
                         "восстановить n_results/n_user_messages/"
                         "n_actions_without_result/frac_actions_without_result")
    args = ap.parse_args()

    # ─── фаза 5a: parquet-режим обходит SQL/БД целиком ───
    if args.actions_from or args.thoughts_from or args.metadata_from:
        run_parquet_mode(args)
        return

    if args.overwrite and Path(args.out).exists():
        Path(args.out).unlink()
    fresh = not Path(args.out).exists()

    print(f"[connect] {args.db_url.split('@')[-1]}")
    engine = create_engine(args.db_url)

    print("[chains] loading...")
    chains_df = pd.read_sql(text(CHAIN_SQL), engine)
    chains_df["chain_attempt_id"] = chains_df["chain_attempt_id"].astype(str)
    print(f"[chains] {len(chains_df)} after filters")

    if args.offset:
        chains_df = chains_df.iloc[args.offset:]
    if args.limit:
        chains_df = chains_df.iloc[: args.limit]

    if args.dry_run:
        print(f"[dry-run] would process {len(chains_df)} chains")
        engine.dispose()
        return

    done = load_done_ids(args.out) if args.resume else set()
    chains_df = chains_df[~chains_df["chain_attempt_id"].isin(done)]
    print(f"[resume] already done: {len(done)}, todo: {len(chains_df)}")

    if chains_df.empty:
        print("[done] nothing to do")
        engine.dispose()
        return

    use_full = not args.no_full
    include_thoughts = args.thoughts and use_full
    if args.thoughts and not use_full:
        print("[warn] --thoughts ignored (needs --full)", file=sys.stderr)

    f, writer = open_writer(args.out, fresh=fresh)
    # Файл пропусков: перезаписываем, заголовок пишется всегда (в т.ч. при 0 пропусков).
    skip_f, skip_writer = open_skips_writer(args.skips_out)
    t0 = time.time()
    n_done = 0
    n_empty = 0
    n_skipped = 0
    skip_reasons = Counter()

    all_chains = chains_df.to_dict("records")
    try:
        for start in range(0, len(all_chains), args.chunk_chains):
            chunk = all_chains[start: start + args.chunk_chains]
            ids = [c["chain_attempt_id"] for c in chunk]
            print(f"[chunk {start // args.chunk_chains + 1}] {len(chunk)} chains...")

            sql_a = build_in_sql_literal(ACTIONS_SQL_TEMPLATE, ids)
            actions_df = pd.read_sql(text(sql_a), engine)
            if not actions_df.empty:
                actions_df["chain_attempt_id"] = actions_df["chain_attempt_id"].astype(str)
                actions_df["step_attempt_id"] = actions_df["step_attempt_id"].astype(str)
            print(f"  actions: {len(actions_df)}")

            full_df = None
            if use_full:
                sql_f = build_in_sql_literal(FULL_SQL_TEMPLATE, ids)
                full_df = pd.read_sql(text(sql_f), engine)
                if not full_df.empty:
                    full_df["chain_attempt_id"] = full_df["chain_attempt_id"].astype(str)
                    full_df["step_attempt_id"] = full_df["step_attempt_id"].astype(str)
                print(f"  full: {len(full_df)}")

            a_by_chain = defaultdict(list)
            if not actions_df.empty:
                for r in actions_df.to_dict("records"):
                    a_by_chain[r["chain_attempt_id"]].append(r)

            f_by_chain = defaultdict(list)
            if full_df is not None and not full_df.empty:
                for r in full_df.to_dict("records"):
                    f_by_chain[r["chain_attempt_id"]].append(r)

            for chain in chunk:
                cid = chain["chain_attempt_id"]
                a_rows = a_by_chain.get(cid, [])
                if not a_rows:
                    if args.include_empty:
                        writer.writerow(empty_metrics(chain))
                        n_empty += 1
                    continue
                f_rows = f_by_chain.get(cid, []) if use_full else None
                try:
                    g = build_graph(a_rows, f_rows, include_thoughts=include_thoughts)
                    writer.writerow(extract_metrics(g, chain, has_full=use_full))
                    n_done += 1
                except Exception as e:
                    # Не пропускаем молча: пишем причину в graph_skips.csv и
                    # продолжаем с остальными цепочками (одна ошибка не роняет прогон).
                    n_skipped += 1
                    skip_reasons[type(e).__name__] += 1
                    skip_writer.writerow({
                        "chain_attempt_id": cid,
                        "error_type": type(e).__name__,
                        "error_message": str(e),
                        "occurred_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    })
                    print(f"[skip {cid}] {type(e).__name__}: {e}", file=sys.stderr)

            f.flush()
            elapsed = time.time() - t0
            rate = (n_done + n_empty) / elapsed if elapsed > 0 else 0
            print(f"[progress] {n_done}+{n_empty}empty / {len(all_chains)} "
                  f"({rate:.1f}/sec, {elapsed:.0f}s)")

    except KeyboardInterrupt:
        print("\n[interrupt] flushing...")
    finally:
        try:
            f.flush()
            f.close()
        except Exception:
            pass
        try:
            skip_f.flush()
            skip_f.close()
        except Exception:
            pass
        engine.dispose()

    # Сводка по пропускам: сколько цепочек на входе, сколько записано/пропущено и
    # top-5 причин (по error_type). Пропущенные цепочки в chain_features.csv НЕ
    # попадают (прежнее поведение), но теперь видны в graph_skips.csv.
    top_reasons = skip_reasons.most_common(SKIP_REASONS_TOP)
    print(
        f"[skips] total_chains_in={len(all_chains)}, written={n_done}, "
        f"skipped={n_skipped}, empty={n_empty}, skip_reasons={top_reasons} "
        f"→ {args.skips_out}"
    )
    print(f"[done] {n_done} chains + {n_empty} empty → {args.out}")


if __name__ == "__main__":
    main()