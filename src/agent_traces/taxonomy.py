#!/usr/bin/env python3
"""
taxonomy.py — гибридная таксономия для трейсов LLM-агентов.

Режимы: actions (legacy Act-ONOMY + Act-ONOMY sub-action + CoALA),
thoughts (rule-based из v_agent_trace_full), both.
Источники: Act-ONOMY (arXiv, SophiaGao/Act-ONOMY); CoALA (Sumers et al. 2023).
"""
import argparse
import hashlib
import json
import os
import re
import sys

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text


load_dotenv()
DB_URL = os.environ.get("ATA_DB_URL")


# Плоский маппинг "имя инструмента → одна из 10 категорий Act-ONOMY".
# Используется legacy-разметкой get_actonomy; для новой разметки — ACTION_TO_SUBACTION.
ACTION_TO_ACTONOMY = {
    # Файловая система: чтение/листинг/поиск → Retrieval, запись/правка → Grounding
    "read": "Retrieval", "read_file": "Retrieval", "filesystem_read_file": "Retrieval",
    "list_files": "Retrieval", "dir_list": "Retrieval", "filesystem_list_directory": "Retrieval",
    "filesystem_list_directory_with_sizes": "Retrieval", "filesystem_directory_tree": "Retrieval",
    "filesystem_get_file_info": "Retrieval", "filesystem_list_allowed_directories": "Retrieval",
    "glob": "Retrieval", "grep": "Retrieval", "search_files": "Retrieval",
    "filesystem_search_files": "Retrieval", "file_fetch": "Retrieval",
    "write": "Grounding", "write_file": "Grounding", "filesystem_write_file": "Grounding",
    "edit": "Grounding", "edit_batch": "Grounding", "edit_text": "Grounding",
    "patch": "Grounding", "apply_patch": "Grounding", "filesystem_edit_file": "Grounding",
    "filesystem_move_file": "Grounding", "filesystem_create_directory": "Grounding",

    # Код и ОС: исполнение команд → Executing, поиск по коду → Retrieval
    "exec": "Executing", "bash": "Executing", "terminal": "Executing",
    "execute_code": "Executing", "run_command": "Executing", "run_script": "Executing",
    "process": "Executing",
    "query_code": "Retrieval", "search_code": "Retrieval",

    # Excel: чтение → Retrieval, запись/форматирование → Grounding
    "excel_read_data_from_excel": "Retrieval", "excel_get_workbook_metadata": "Retrieval",
    "excel_get_merged_cells": "Retrieval",
    "excel_validate_formula_syntax": "Evaluating",
    "excel_write_data_to_excel": "Grounding", "excel_create_workbook": "Grounding",
    "excel_create_worksheet": "Grounding", "excel_format_range": "Grounding",
    "excel_apply_formula": "Grounding", "excel_copy_range": "Grounding",
    "excel_copy_worksheet": "Grounding", "excel_create_pivot_table": "Grounding",
    "excel_delete_sheet_columns": "Grounding", "excel_delete_sheet_rows": "Grounding",
    "excel_delete_worksheet": "Grounding", "excel_insert_rows": "Grounding",
    "excel_rename_worksheet": "Grounding",

    # DOCX: чтение → Retrieval, запись → Grounding
    "docx_inspect_document": "Retrieval", "docx_read_table": "Retrieval", "docx_read_text": "Retrieval",
    "docx_write_document": "Grounding",
    "office_officecli": "Grounding",

    # Веб и зрение: загрузка/поиск/анализ → Retrieval, браузерные действия → Grounding
    "web_fetch": "Retrieval", "web_search": "Retrieval", "browse_page": "Retrieval",
    "vision_analyze": "Retrieval", "view_image": "Retrieval", "image": "Retrieval", "ocr_pdf": "Retrieval",
    "browser": "Grounding", "browser_click": "Grounding", "browser_back": "Grounding",
    "video_generate": "Grounding", "canvas": "Grounding",

    # Мета-инструменты: планирование задач → Planning
    "task": "Planning", "todo": "Planning", "todowrite": "Planning",
    "update_plan": "Planning", "update_goal": "Planning", "create_goal": "Planning",
    "delegate_task": "Planning", "subagents": "Planning", "schedule_subagent": "Planning",
    "sessions_spawn": "Planning", "sessions_yield": "Planning", "cron": "Planning",
    "wait_task": "Planning", "skill": "Planning", "skill_view": "Planning", "skills_list": "Planning",

    # Мета-инструменты: чтение контекста/результатов → Retrieval
    "peek_task": "Retrieval", "get_task_result": "Retrieval",
    "session_search": "Retrieval", "session_status": "Retrieval", "sessions_history": "Retrieval",

    # Мета-инструменты: оценка/решение/обучение
    "verify_and_record": "Evaluating", "task_acceptance_review": "Evaluating",
    "cancel_task": "Deciding", "discard_child_result": "Deciding",
    "skill_manage": "Learning", "skill_workshop": "Learning",

    # Коммуникация
    "message": "Communication", "send_file": "Communication", "sessions_send": "Communication",

    # Память
    "memory_get": "Memory", "memory_search": "Memory", "tree_read": "Memory", "tree_note": "Memory",

    # VCS и прочее
    "vcs_diff": "Retrieval", "vcs_status": "Retrieval",
    "gateway": "Grounding",
    "browser_navigate": "Retrieval", "browser_snapshot": "Retrieval", "browser_console": "Executing",
    "question": "Communication",
    "NULL": "Unknown", None: "Unknown"
}


# Детальный маппинг "имя инструмента → (actonomy, sub-action)" по Act-ONOMY.
# Используется новой разметкой get_actonomy_and_subaction.
# Ключ — значение поля action в v_agent_trace_actions (имя инструмента,
# не step_versions.action); arguments могут быть объектом/массивом/строкой.
ACTION_TO_SUBACTION = {
    # Файловая система
    "read":                     ("Retrieval", "from_local_corpus"),
    "read_file":                ("Retrieval", "from_local_corpus"),
    "filesystem_read_file":     ("Retrieval", "from_local_corpus"),
    "list_files":               ("Retrieval", "from_local_corpus"),
    "dir_list":                 ("Retrieval", "from_local_corpus"),
    "filesystem_list_directory": ("Retrieval", "from_local_corpus"),
    "filesystem_list_directory_with_sizes": ("Retrieval", "from_local_corpus"),
    "filesystem_directory_tree": ("Retrieval", "from_local_corpus"),
    "filesystem_get_file_info": ("Retrieval", "from_local_corpus"),
    "filesystem_list_allowed_directories": ("Retrieval", "from_local_corpus"),
    "glob":                     ("Retrieval", "from_local_corpus"),
    "grep":                     ("Retrieval", "from_local_corpus"),
    "search_files":             ("Retrieval", "from_local_corpus"),
    "filesystem_search_files":  ("Retrieval", "from_local_corpus"),
    "file_fetch":               ("Retrieval", "from_local_corpus"),
    "write":                    ("Grounding", "with_digital_environments"),
    "write_file":               ("Grounding", "with_digital_environments"),
    "filesystem_write_file":    ("Grounding", "with_digital_environments"),
    "edit":                     ("Grounding", "with_digital_environments"),
    "edit_batch":               ("Grounding", "with_digital_environments"),
    "edit_text":                ("Grounding", "with_digital_environments"),
    "patch":                    ("Grounding", "with_digital_environments"),
    "apply_patch":              ("Grounding", "with_digital_environments"),
    "filesystem_edit_file":     ("Grounding", "with_digital_environments"),
    "filesystem_move_file":     ("Grounding", "with_digital_environments"),
    "filesystem_create_directory": ("Grounding", "with_digital_environments"),

    # Код и ОС
    "exec":          ("Executing", "executing_plan"),
    "bash":          ("Executing", "executing_plan"),
    "terminal":      ("Executing", "executing_plan"),
    "execute_code":  ("Executing", "executing_plan"),
    "run_command":   ("Executing", "executing_plan"),
    "run_script":    ("Executing", "executing_plan"),
    "process":       ("Executing", "executing_plan"),
    "query_code":    ("Retrieval", "from_local_corpus"),
    "search_code":   ("Retrieval", "from_local_corpus"),
    "browser_console": ("Executing", "executing_plan"),

    # Excel
    "excel_read_data_from_excel":   ("Retrieval", "from_local_corpus"),
    "excel_get_workbook_metadata":  ("Retrieval", "from_local_corpus"),
    "excel_get_merged_cells":       ("Retrieval", "from_local_corpus"),
    "excel_validate_formula_syntax": ("Evaluating", "against_goals"),
    "excel_write_data_to_excel":    ("Grounding", "with_digital_environments"),
    "excel_create_workbook":        ("Grounding", "with_digital_environments"),
    "excel_create_worksheet":       ("Grounding", "with_digital_environments"),
    "excel_format_range":           ("Grounding", "with_digital_environments"),
    "excel_apply_formula":          ("Grounding", "with_digital_environments"),
    "excel_copy_range":             ("Grounding", "with_digital_environments"),
    "excel_copy_worksheet":         ("Grounding", "with_digital_environments"),
    "excel_create_pivot_table":     ("Grounding", "with_digital_environments"),
    "excel_delete_sheet_columns":   ("Grounding", "with_digital_environments"),
    "excel_delete_sheet_rows":      ("Grounding", "with_digital_environments"),
    "excel_delete_worksheet":       ("Grounding", "with_digital_environments"),
    "excel_insert_rows":            ("Grounding", "with_digital_environments"),
    "excel_rename_worksheet":       ("Grounding", "with_digital_environments"),

    # DOCX
    "docx_inspect_document": ("Retrieval", "from_local_corpus"),
    "docx_read_table":       ("Retrieval", "from_local_corpus"),
    "docx_read_text":        ("Retrieval", "from_local_corpus"),
    "docx_write_document":   ("Grounding", "with_digital_environments"),
    "office_officecli":      ("Grounding", "with_digital_environments"),

    # Веб и зрение
    "web_fetch":        ("Retrieval", "from_open_web"),
    "web_search":       ("Retrieval", "from_open_web"),
    "browse_page":      ("Retrieval", "from_open_web"),
    "browser_snapshot": ("Retrieval", "from_open_web"),
    "vision_analyze":   ("Grounding", "with_digital_environments"),
    "view_image":       ("Retrieval", "from_local_corpus"),
    "image":            ("Retrieval", "from_local_corpus"),
    "ocr_pdf":          ("Retrieval", "from_local_corpus"),
    "browser":          ("Grounding", "with_digital_environments"),
    "browser_click":    ("Grounding", "with_digital_environments"),
    "browser_back":     ("Grounding", "with_digital_environments"),
    "browser_navigate": ("Grounding", "with_digital_environments"),
    "video_generate":   ("Grounding", "with_digital_environments"),
    "canvas":           ("Grounding", "with_digital_environments"),

    # Планирование
    "task":              ("Planning", "decomposing_tasks"),
    "update_plan":       ("Planning", "modifying_plans"),
    "update_goal":       ("Planning", "formulating_workflows"),
    "create_goal":       ("Planning", "formulating_workflows"),
    "delegate_task":     ("Planning", "decomposing_tasks"),
    "subagents":         ("Planning", "decomposing_tasks"),
    "schedule_subagent": ("Planning", "decomposing_tasks"),
    "sessions_spawn":    ("Planning", "decomposing_tasks"),
    "sessions_yield":    ("Executing", "terminating"),
    "cron":              ("Planning", "formulating_workflows"),
    "wait_task":         ("Retrieval", "from_relevant_context"),

    # Библиотека навыков
    "skill":       ("Retrieval", "from_skill_library"),
    "skill_view":  ("Retrieval", "from_skill_library"),
    "skills_list": ("Retrieval", "from_skill_library"),

    # Контекст задачи
    "peek_task":       ("Retrieval", "from_relevant_context"),
    "get_task_result": ("Retrieval", "from_relevant_context"),

    # Память
    "session_search":   ("Memory", "reading_memory"),
    "session_status":   ("Memory", "reading_memory"),
    "sessions_history": ("Memory", "reading_memory"),
    "memory_get":       ("Memory", "reading_memory"),
    "memory_search":    ("Memory", "reading_memory"),
    "tree_read":        ("Memory", "reading_memory"),
    "tree_note":        ("Memory", "storing_information"),
    "todo":             ("Memory", "storing_information"),
    "todowrite":        ("Memory", "storing_information"),

    # Оценка / решение / обучение
    "verify_and_record":     ("Evaluating", "against_goals"),
    "task_acceptance_review": ("Evaluating", "against_gold_references"),
    "cancel_task":           ("Deciding", "terminating"),
    "discard_child_result":  ("Deciding", "accepting_rejecting"),
    "skill_manage":          ("Learning", "updating_reasoning"),
    "skill_workshop":        ("Learning", "updating_reasoning"),

    # Коммуникация: в Act-ONOMY относится к Grounding (with_users / with_other_agents)
    "message":       ("Grounding", "with_users"),
    "question":      ("Grounding", "with_users"),
    "send_file":     ("Grounding", "with_users"),
    "sessions_send": ("Grounding", "with_other_agents"),

    # VCS
    "vcs_diff":    ("Retrieval", "from_local_corpus"),
    "vcs_status":  ("Retrieval", "from_local_corpus"),
    "gateway":     ("Grounding", "with_digital_environments"),
}


# Адаптация CoALA: Memory — компонент (чтение/запись → Internal), Executing у нас —
# External (инструменты), Retrieval по умолчанию External (файл/веб = world state).
# Исключения для Retrieval/Executing — в SUBACTION_TO_coala.
ACTONOMY_TO_coala = {
    # Internal — операции над собственным состоянием/контекстом
    "Reasoning":  "Internal",
    "Planning":   "Internal",
    "Deciding":   "Internal",
    "Evaluating": "Internal",
    "Reflecting": "Internal",
    "Learning":   "Internal",
    "Memory":     "Internal",

    # External — взаимодействие с миром, пользователями, инструментами
    "Grounding":     "External",
    "Executing":     "External",
    "Retrieval":     "External",

    # Fallback для старых ярлыков
    "Communication": "External",

    "Unknown": "Unknown",
    "Other":   "Other",
}


# Точечные override поверх ACTONOMY_TO_coala: Retrieval из внутреннего контекста
# агента и meta-операция terminating → Internal. Остальные Retrieval (файл/веб)
# остаются External.
SUBACTION_TO_coala = {
    ("Retrieval", "from_relevant_context"): "Internal",  # peek_task / get_task_result
    ("Retrieval", "from_skill_library"):    "Internal",  # skill / skill_view / skills_list
    ("Executing", "terminating"):           "Internal",  # sessions_yield
}


# Regex с границами слов для команд чтения через shell (ls/cat/... → Retrieval).
# \b не даёт ловить "concat ", "tools ", "refind " и т.п.
_SHELL_READ_RE = re.compile(r"\b(ls|cat|head|tail|grep|find|pwd|sed|awk|wc|tree)\b")

# Ключи аргументов, под которыми разные модели/харнесы кладут командную строку.
_COMMAND_KEYS = ("command", "cmd", "script")


def get_command(arguments):
    """
    Достаёт командную строку из аргументов действия (fallback по ключам).

    Разные модели/харнесы кладут команду в разные поля: `command` (openai-style),
    `cmd`, `script`. Значение может быть строкой или argv-списком. Возвращает
    строку (для списка — через пробел) либо "".
    """
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception:
            return ""
    if not isinstance(arguments, dict):
        return ""
    for k in _COMMAND_KEYS:
        v = arguments.get(k)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, list) and v:
            return " ".join(str(x) for x in v)
    return ""


def refine_by_arguments(action, arguments):
    """
    Уточняет actonomy (одна строка) для «обманчивых» инструментов по arguments.
    Возвращает новую actonomy или None. Только для legacy-разметки, не менять.
    """
    if action not in {"bash", "exec", "terminal", "run_command", "run_script", "process",
                      "office_officecli", "browser", "read"}:
        return None

    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception:
            arguments = {}
    if not isinstance(arguments, dict):
        return None

    if action in {"bash", "exec", "terminal", "run_command", "run_script", "process"}:
        cmd = get_command(arguments).lower()
        # Установка пакетов меняет среду → Grounding
        if any(x in cmd for x in ["pip install", "apt-get", "apt install", "npm install"]):
            return "Grounding"
        # Чтение файлов через shell → Retrieval (границы слов: не ловить concat/tools/refind)
        if _SHELL_READ_RE.search(cmd):
            return "Retrieval"
        return "Executing"

    if action == "office_officecli":
        cmd = get_command(arguments).lower()
        if any(x in cmd for x in ["query", "get", "view", "read"]):
            return "Retrieval"
        return "Grounding"

    if action == "browser":
        act = str(arguments.get("action", "")).lower()
        if act in {"goto", "open", "navigate", "back"}:
            return "Retrieval"
        return "Grounding"

    if action == "read":
        # "command" в аргументах = shell-вызов, а не чтение файла
        if any(k in arguments for k in _COMMAND_KEYS):
            return "Executing"
        return "Retrieval"

    return None


def refine_v2_by_arguments(action, arguments):
    """
    Уточняет (actonomy, subaction) для «обманчивых» инструментов по arguments.
    Возвращает кортеж или None. Отличие от legacy: различает executing_plan /
    executing_debug и browser всегда Grounding (навигация = взаимодействие).
    """
    if action not in {"bash", "exec", "terminal", "run_command", "run_script",
                      "process", "office_officecli", "browser", "browser_console", "read"}:
        return None

    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception:
            arguments = {}
    if not isinstance(arguments, dict):
        return None

    if action in {"bash", "exec", "terminal", "run_command", "run_script", "process"}:
        cmd = get_command(arguments).lower()
        if any(x in cmd for x in ["pip install", "apt-get", "apt install", "npm install"]):
            return ("Grounding", "with_digital_environments")
        if _SHELL_READ_RE.search(cmd):
            return ("Retrieval", "from_local_corpus")
        # Признаки отладки/тестов — отдельный sub-action
        if any(x in cmd for x in ["pytest", "npm test", "make test",
                                   "--debug", " -v ", "traceback"]):
            return ("Executing", "executing_debug")
        return ("Executing", "executing_plan")

    if action == "office_officecli":
        cmd = get_command(arguments).lower()
        if any(x in cmd for x in ["query", "get", "view", "read"]):
            return ("Retrieval", "from_local_corpus")
        return ("Grounding", "with_digital_environments")

    if action == "browser":
        return ("Grounding", "with_digital_environments")

    # Консоль браузера — исполнение JS, не чтение
    if action == "browser_console":
        return ("Executing", "executing_plan")

    if action == "read":
        if any(k in arguments for k in _COMMAND_KEYS):
            return ("Executing", "executing_plan")
        return ("Retrieval", "from_local_corpus")

    return None


def get_actonomy(action, arguments):
    """
    Legacy-разметка: 10 категорий Act-ONOMY (одна строка).
    Порядок: refine_by_arguments → ACTION_TO_ACTONOMY → "Other".
    """
    if action is None or pd.isna(action):
        return "Unknown"
    refined = refine_by_arguments(action, arguments)
    if refined:
        return refined
    return ACTION_TO_ACTONOMY.get(action, "Other")


def get_actonomy_and_subaction(action, arguments):
    """
    Новая разметка: (actonomy, sub-action) по Act-ONOMY.
    Порядок: refine_v2_by_arguments → ACTION_TO_SUBACTION → fallback через legacy
    с переименованием Execution→Executing, Reflection→Reflecting, subaction=None.
    """
    if action is None or pd.isna(action):
        return ("Unknown", None)

    refined = refine_v2_by_arguments(action, arguments)
    if refined:
        return refined

    if action in ACTION_TO_SUBACTION:
        return ACTION_TO_SUBACTION[action]

    fallback_actonomy = ACTION_TO_ACTONOMY.get(action, "Other")
    rename = {"Execution": "Executing", "Reflection": "Reflecting"}
    fallback_actonomy = rename.get(fallback_actonomy, fallback_actonomy)
    return (fallback_actonomy, None)


def get_coala(actonomy, subaction):
    """
    CoALA-интерпретация (Internal / External / Other) для новой схемы.
    Override через SUBACTION_TO_coala (внутренний контекст и meta), иначе
    плоский ACTONOMY_TO_coala. Memory → Internal; Retrieval → External,
    кроме from_relevant_context / from_skill_library.
    """
    key = (actonomy, subaction)
    if key in SUBACTION_TO_coala:
        return SUBACTION_TO_coala[key]
    return ACTONOMY_TO_coala.get(actonomy, "Other")


# Regex-паттерны для rule-based классификации мыслей.
# При равенстве score приоритет: Reflecting > Planning > Reasoning >
# Verification > Completion (рефлексия важнее для анализа поведения,
# но Verification важнее Completion).
# Паттерны английские (границы слов \b); для Verification/Completion
# добавлена пара русских на случай русскоязычных ответов модели.
THOUGHT_PATTERNS = {
    "Reflecting": [
        r"\b(previous|last|earlier)\s+(attempt|try|step|action)\b",
        r"\b(fail(ed|ure)|went wrong|didn'?t work|not work(ed)?)\b",
        r"\b(mistake|error|issue|problem|wrong|incorrect|bug)\b",
        r"\b(let me|i (should|need to)) (re-?try|try again|fix|correct)\b",
        r"\b(realize[ds]?|realiz(e|ing)|i was wrong)\b",
        r"\b(learned|insight|takeaway)\b",
    ],
    "Planning": [
        r"\b(first|next|then|finally|after that|step \d)\b",
        r"\b(i'?ll|i will|i'?m going to|let me|we need to)\b",
        r"\b(plan|strategy|approach|step(s)?)\b:",
        r"^\s*(1\.|2\.|-|\*)\s",
        r"\b(before|after) (doing|we|i)\b",
        r"\b(goal|objective|target)\b",
    ],
    "Reasoning": [
        r"\b(because|therefore|thus|hence|so)\b",
        r"\b(if|when) .{0,60}(then|we can|we should|it means)\b",
        r"\b(this|that|it) (means|implies|suggests|indicates)\b",
        r"\b(reason|logic|infer|conclude|deduce)\b",
        r"\b(given that|assuming|considering|since)\b",
    ],
    "Verification": [
        r"\bchecks? (pass|passed|fail|failed)\b",
        r"\btests? (pass|passed|fail|failed)\b",
        r"\ball (checks|tests) (pass|passed|fail|failed)\b",
        r"\b(passed|failed) (the )?(checks?|tests?|validation|requirements)\b",
        r"\bvalidation (passed|failed|passes|fails)\b",
        r"\bverif\w+\b",
        r"\bvalidat\w+\b",
        r"\ball requirements (are )?met\b",
        r"\brequirements (are )?met\b",
        r"\b(провер\w+|валидац\w+)\b",
    ],
    "Completion": [
        r"\bhas been (created|saved|written|updated|generated|stored|exported)\b",
        r"\b(created|saved|written|updated|generated|exported) successfully\b",
        r"\bsuccessfully (created|saved|written|updated|generated|exported)\b",
        r"\bfile (created|saved|written|generated)\b",
        r"\bcreated (with|the file|as requested)\b",
        r"\bwritten to\b",
        r"\b(task|work|job)\s+(is\s+)?(completed|complete|done|finished)\b",
        r"\b(completed|finished|done)\b",
        r"\b(создан\w*|сохранён\w*|завершен\w*|выполнен\w*|готово|успешно)\b",
    ],
    "Other": [],
}


def classify_thought(text):
    """
    Rule-based классификация мысли: Reasoning / Reflecting / Planning /
    Verification / Completion / Other.
    Возвращает dict с thought_type, matched (сработавшие паттерны),
    confidence (доля совпадений лучшего типа) и first_sentence (~200 символов).
    Ограничения: не учитывает отрицания и контекст — baseline для сравнения с LLM.
    """
    if text is None or not isinstance(text, str) or not text.strip():
        return {
            "thought_type": "Empty",
            "matched": [],
            "confidence": 0.0,
            "first_sentence": "",
        }

    text_lower = text.lower()
    scores = {k: 0 for k in THOUGHT_PATTERNS}
    matched = []
    for ttype, patterns in THOUGHT_PATTERNS.items():
        if ttype == "Other":
            continue
        for p in patterns:
            if re.search(p, text_lower):
                scores[ttype] += 1
                matched.append((ttype, p))

    priority = {"Reflecting": 5, "Planning": 4, "Reasoning": 3,
                "Verification": 2, "Completion": 1, "Other": 0}

    if all(v == 0 for v in scores.values()):
        # Other = ни один паттерн не сработал → положительной уверенности нет.
        # 0.0 согласовано с Empty и не выдаёт вымышленные 0.3 («уверены на 0.3»).
        thought_type = "Other"
        confidence = 0.0
    else:
        best = max(scores.items(), key=lambda kv: (kv[1], priority[kv[0]]))
        thought_type = best[0]
        total_hits = sum(scores.values())
        confidence = min(1.0, scores[thought_type] / max(total_hits, 1))

    first_sentence = re.split(r"[.!?]\s", text.strip(), maxsplit=1)[0][:200]

    return {
        "thought_type": thought_type,
        "matched": matched,
        "confidence": round(confidence, 2),
        "first_sentence": first_sentence,
    }


# Типы не-текстовых блоков content: это вызовы/результаты инструментов, а не мысли.
_NON_TEXT_BLOCK_TYPES = {
    "tool_use", "tool_call", "toolcall", "function_call", "function", "tool_result",
}

# Границы предложений/списков: после них блоки склеиваются переводом строки,
# внутри предложения — пробелом (см. _join_parts).
_SENTENCE_END_RE = re.compile(r"[.!?:;…)\]`\"']$")

# Блок-элемент списка («- ...», «* ...», «1. ...») — начинается с новой строки.
_LIST_ITEM_RE = re.compile(r"^\s*([-*•]|\d+[.)])\s")


def _join_parts(parts):
    """
    Склеивает текстовые блоки одного content в единый текст БЕЗ склейки слов.

    opencode (и частично openclaw) отдаёт мысль несколькими соседними
    text-блоками, которые продолжают одно предложение. Если соединять их
    без разделителя или переводом строки, получаются артефакты вида
    «created» + «with» → «createdwith», «xlsx» + «created» → «xlsxcreated»
    (искажают regex и первую фразу). Поэтому:

    - блок после конца предложения (`. ! ? : ; … ) ] ` " '`) → перевод строки
      (сохраняет структуру списков/абзацев: «All checks pass:\n- ...»);
    - блок-элемент списка («- ...», «* ...», «1. ...») → с новой строки;
    - блок внутри предложения → пробел: «... has been created with the merged data.»;
    - пустой блок → разделитель абзаца (одиночный перевод строки).

    Для одиночного блока результат совпадает с прежним поведением.
    """
    out = ""
    for raw in parts:
        part = raw.strip()
        if not part:
            if out and not out.endswith("\n"):
                out += "\n"
            continue
        if not out:
            out = part
        elif out.endswith("\n") or _SENTENCE_END_RE.search(out) or _LIST_ITEM_RE.match(part):
            out += "\n" + part
        else:
            out += " " + part
    return out


def _extract_text(content):
    """
    Извлекает из jsonb-поля content (v_agent_trace_full.content) ТОЛЬКО текст.

    content — читаемая проекция события: str, dict {...} или список блоков.
    Учитываются только текстовые блоки ({"type": "text", "text": ...} / обычная
    строка / {"text": ...}). tool_use-блоки и прочий не-текстовый content
    игнорируются и дают "" (→ Empty), а не обрезанный JSON-дамп, который уходил в Other.
    Строка, похожая на сериализованный JSON (начинается с { или [), разбирается как
    блоки, если это валидный JSON; иначе возвращается как обычный текст. Несколько
    текстовых блоков склеиваются через _join_parts (без склейки слов).
    """
    if content is None:
        return ""
    if isinstance(content, str):
        s = content.strip()
        if s[:1] in ("{", "["):
            try:
                parsed = json.loads(s)
            except Exception:
                # не JSON (напр. "[step 1] ...") — оставляем как текст
                return content
            return _extract_text(parsed)
        return content
    if isinstance(content, dict):
        btype = str(content.get("type", "")).lower()
        if btype in _NON_TEXT_BLOCK_TYPES:
            return ""
        if isinstance(content.get("text"), str):
            return content["text"]
        if isinstance(content.get("parts"), list):
            return _extract_text(content["parts"])
        if isinstance(content.get("content"), (str, list, dict)):
            return _extract_text(content["content"])
        return ""  # текстовых блоков нет → Empty, не Other
    if isinstance(content, list):
        parts = []
        for b in content:
            t = _extract_text(b)
            if t:
                parts.append(t)
        return _join_parts(parts)
    return ""


# Служебные «мысли»: маркеры/битые токены, а НЕ текст модели (→ "" → Empty, не Other).
# Тексты-отказы модели («I cannot help», «don't have access») сюда НЕ входят —
# это реальные мысли вне таксономии, они остаются Other.
_MEDIA_TOKEN_RE = re.compile(r"MEDIA:\S+")
_BROKEN_TOKEN_RE = re.compile(r"<unk>|<\|[^|>]*\|>")
_SERVICE_FILLER_RE = re.compile(r"[\s,.;:!?_\-]+")


def _is_service_only(stripped):
    """
    True, если после strip() строка состоит только из служебных токенов
    (NO_REPLY, MEDIA:*, <unk>, <|...|>). Логика вынесена из _strip_service_text,
    чтобы is_meaningful_text и _strip_service_text не разъезжались.
    """
    # 1. Одиночный маркер NO_REPLY (в т.ч. "NO_REPLY\n" → после strip() "NO_REPLY").
    if stripped == "NO_REPLY":
        return True

    # 2. Только вложения MEDIA:<файл> — не рассуждение.
    if "MEDIA:" in stripped and not _MEDIA_TOKEN_RE.sub("", stripped).strip():
        return True

    # 3. Только битые токены <unk> / <|...|> (между ними допустимы пробелы/пунктуация).
    if ("<unk>" in stripped or "<|" in stripped) and not _SERVICE_FILLER_RE.sub("", _BROKEN_TOKEN_RE.sub("", stripped)):
        return True

    return False


def _strip_service_text(text):
    """
    Отбрасывает служебные «мысли» в "" (→ Empty, не Other):
    - одиночный маркер NO_REPLY (служебный токен openclaw);
    - строку только из вложений MEDIA:<файл> (без содержательной части);
    - строку только из битых токенов <unk> / <|...|> (без содержательной части).
    «Содержательная часть» остаётся неприкосновенной: если кроме служебного токена
    есть обычный текст, функция возвращает исходный text без изменений.
    Не-string и пустая строка возвращаются как есть. Проверка «служебности» живёт
    в _is_service_only — единый источник правды вместе с is_meaningful_text.
    """
    if not isinstance(text, str):
        return text
    s = text.strip()
    if not s:
        return text
    if _is_service_only(s):
        return ""
    return text


def is_meaningful_text(text):
    """True, если текст не пустой, не служебный и после strip() длиннее 5 символов."""
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    return len(stripped) > 5 and not _is_service_only(stripped)


# Приоритет источников мыслей: native — достовернее, bridge — резервный.
_THOUGHT_STREAM_PRIO = {"native": 0, "tool_trace": 1, "bridge": 2}


def canon_content_for_hash(content):
    """
    Каноническое строковое представление content для хэширования.
    dict/list → json.dumps(sort_keys=True, ensure_ascii=False);
    str → как есть; None → "None"; прочее → str(content).

    Зачем: taxonomy читает f.content как jsonb (Python dict/list через psycopg2), а
    graphectory_pipeline читает content::text (строка). Без канонизации
    md5({"text": "abc"}) != md5('{"text": "abc"}') и одинаковое сообщение из двух
    источников получает разный хэш — дедуп не срабатывает.

    Ограничение (не «чиним» молча): для str канонизация не выполняется — строка
    возвращается как есть. Поэтому хэши совпадут только если JSON-проекция из БД
    отформатирована так же, как json.dumps (напр. пробел после ':' и после ',').
    Если проекция приходит с другим форматированием — хэши разойдутся, и это
    документируется здесь, а не молча исправляется.
    """
    if content is None:
        return "None"
    if isinstance(content, (dict, list)):
        return json.dumps(content, sort_keys=True, ensure_ascii=False)
    return str(content)


def dedup_thoughts(df, role="assistant"):
    """
    Убирает дубли мыслей. Ключ —
    (chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content))).
    При совпадении ключа оставляет строку с приоритетом потока
    native > tool_trace > bridge > прочие.

    Ключ по хэшу контента (а не по event_order) ловит одинаковый текст в разных
    потоках (дедуп) и НЕ схлопывает разные тексты на одном event_order.
    Стабильная сортировка: (приоритет потока, event_order, исходный индекс строки)
    — детерминизм при равном приоритете.

    Если задан ``role`` и колонка ``role`` есть во входе, дедуплицируются только
    строки этой роли; остальные строки сохраняются без изменений (нужно графу,
    который считает user/tool-события из той же таблицы).
    """
    if df is None or len(df) == 0:
        return df
    out = df.copy()
    out["_prio"] = (
        out["stream_kind"].map(_THOUGHT_STREAM_PRIO).fillna(99)
        if "stream_kind" in out.columns else 99
    )
    out["_thash"] = out["content"].apply(
        lambda c: hashlib.md5(canon_content_for_hash(c).encode("utf-8")).hexdigest()
    )
    out["_ord"] = range(len(out))
    sort_cols = ["_prio"]
    if "event_order" in out.columns:
        sort_cols.append("event_order")
    sort_cols.append("_ord")
    out = out.sort_values(sort_cols, kind="mergesort")

    subset = ["chain_attempt_id", "step_attempt_id", "_thash"]
    if role is not None and "role" in out.columns:
        is_role = out["role"] == role
        kept = out[is_role].drop_duplicates(subset=subset, keep="first")
        other = out[~is_role]
        out = pd.concat([kept, other], axis=0).sort_values("_ord", kind="mergesort")
    else:
        out = out.drop_duplicates(subset=subset, keep="first")
    return out.drop(columns=["_prio", "_thash", "_ord"]).reset_index(drop=True)


def _label_actions_df(df):
    """Размечает DataFrame действий: ``actonomy_legacy``/``actonomy``/``subaction``/``coala``.

    Повторяет шаги разметки из :func:`run_actions_pipeline` (SQL-путь не меняется),
    но принимает уже готовый DataFrame — источник может быть parquet
    (см. ``parquet_source.load_actions_df``) или CSV. Требуется колонка ``action``;
    ``arguments`` при отсутствии подставляется как ``None``.
    """
    df = df.copy()
    if "action" not in df.columns:
        raise ValueError("в DataFrame действий нет колонки 'action'")
    if "arguments" not in df.columns:
        df["arguments"] = None

    df["actonomy_legacy"] = df.apply(
        lambda r: get_actonomy(r["action"], r["arguments"]), axis=1
    )
    v2 = df.apply(
        lambda r: get_actonomy_and_subaction(r["action"], r["arguments"]), axis=1
    )
    df["actonomy"] = [t[0] for t in v2]
    df["subaction"] = [t[1] for t in v2]
    df["coala"] = df.apply(
        lambda r: get_coala(r["actonomy"], r["subaction"]), axis=1
    )
    return df


def run_actions_pipeline_from_df(actions_df, out_path="actions_with_taxonomy.csv"):
    """Тот же pipeline разметки, что :func:`run_actions_pipeline`, но для готового DataFrame.

    Фаза 5a: источник — parquet (``parquet_source.load_actions_df``) вместо
    ``v_agent_trace_actions``. Принимает DataFrame с колонками
    ``chain_attempt_id, action, arguments, trace_stream_id, event_order,
    action_status`` (лишние колонки сохраняются; ``step_attempt_id`` /
    ``step_index`` / ``harness`` / ``model_identifier`` — опциональны).
    Добавляет ``actonomy_legacy``, ``actonomy``, ``subaction``, ``coala`` и
    пишет CSV в ``out_path``. SQL-путь :func:`run_actions_pipeline` НЕ затрагивается.

    Возвращает размеченный DataFrame.
    """
    if actions_df is None or len(actions_df) == 0:
        print("[run_actions_pipeline_from_df] пустой вход — нечего размечать")
        return actions_df

    df = _label_actions_df(actions_df)
    df.to_csv(out_path, index=False, encoding="utf-8")
    print(f"\n✅ (from_df) Сохранено в {out_path}")
    print(f"   Колонок: {len(df.columns)}")
    print(f"   Строк:   {len(df)}")
    print("\n=== actonomy (новая, Act-ONOMY-совместимая) ===")
    print(df["actonomy"].value_counts())
    print("\n=== subaction (топ-20) ===")
    print(df["subaction"].value_counts().head(20))
    return df



def run_actions_pipeline():
    """
    Читает v_agent_trace_actions, размечает действия и сохраняет
    actions_with_taxonomy.csv. Legacy-колонка (actonomy_legacy)
    идёт рядом с новыми (actonomy, subaction, coala) для сравнения.
    """
    engine = create_engine(DB_URL)

    print("Загрузка v_agent_trace_actions...")
    # valid_for_scoring есть только во v_chain_attempts → фильтруем JOIN'ом (1:1 по попытке).
    # event_order — внутренний номер события в trace_stream_id (не глобальный порядок);
    # поэтому trace_stream_id идёт в ORDER BY перед event_order.
    sql = """
        SELECT a.chain_attempt_id, a.step_attempt_id, a.step_index,
               a.event_order, a.action, a.arguments, a.action_status,
               a.harness, a.model_identifier
        FROM v_agent_trace_actions a
        JOIN v_chain_attempts c ON c.chain_attempt_id = a.chain_attempt_id
        WHERE c.valid_for_scoring IS TRUE
        ORDER BY a.chain_attempt_id, a.trace_stream_id, a.step_attempt_id, a.event_order
    """
    df = pd.read_sql(text(sql), engine)
    print(f"Загружено строк: {len(df)}")

    # Legacy-разметка (для сравнения)
    print("Разметка actonomy_legacy...")
    df["actonomy_legacy"] = df.apply(
        lambda r: get_actonomy(r["action"], r["arguments"]), axis=1
    )

    # Новая разметка
    print("Разметка actonomy + subaction...")
    v2 = df.apply(
        lambda r: get_actonomy_and_subaction(r["action"], r["arguments"]),
        axis=1,
    )
    df["actonomy"]  = [t[0] for t in v2]
    df["subaction"] = [t[1] for t in v2]

    print("Разметка coala (адаптированная)...")
    df["coala"] = df.apply(
        lambda r: get_coala(r["actonomy"], r["subaction"]), axis=1
    )

    out = "actions_with_taxonomy.csv"
    df.to_csv(out, index=False, encoding="utf-8")
    print(f"\n✅ Сохранено в {out}")
    print(f"   Колонок: {len(df.columns)}")
    print(f"   Строк:   {len(df)}")

    # Отчёты по распределениям
    print("\n=== actonomy_legacy (старая, 10 категорий) ===")
    print(df["actonomy_legacy"].value_counts())

    print("\n=== actonomy (новая, Act-ONOMY-совместимая) ===")
    print(df["actonomy"].value_counts())

    print("\n=== subaction (топ-20) ===")
    print(df["subaction"].value_counts().head(20))

    print("\n=== coala (новая, адаптированная) ===")
    print(df["coala"].value_counts())

    # Проверки консистентности
    print("\n=== ПРОВЕРКИ КОНСИСТЕНТНОСТИ ===")

    def check(label, series, expected):
        """Проверяет, что множество значений series совпадает с expected."""
        vals = set(series.unique())
        if not vals:
            print(f"{label}: (нет строк — проверка пропущена)")
            return
        ok = vals == expected
        mark = "✅ OK" if ok else f"⚠️ ожидалось {expected}"
        print(f"{label}: {sorted(vals)} ({mark})")

    comm_in_new = (df["actonomy"] == "Communication").sum()
    print(f"Communication в actonomy (новая): {comm_in_new} "
          f"({'✅ OK' if comm_in_new == 0 else '⚠️ должны были уйти в Grounding'})")

    check("CoALA для actonomy=Memory",
          df.loc[df["actonomy"] == "Memory", "coala"],
          {"Internal"})
    check("CoALA для from_open_web",
          df.loc[df["subaction"] == "from_open_web", "coala"],
          {"External"})
    check("CoALA для from_relevant_context",
          df.loc[df["subaction"] == "from_relevant_context", "coala"],
          {"Internal"})
    check("CoALA для from_skill_library",
          df.loc[df["subaction"] == "from_skill_library", "coala"],
          {"Internal"})
    check("CoALA для terminating",
          df.loc[df["subaction"] == "terminating", "coala"],
          {"Internal"})

    expected_map = {
        "Internal": "Internal cognition",
        "External": "External interaction",
        "Unknown":  "Unknown",
        "Other":    "Unknown",
    }

    # Какие инструменты попали в "Other" (в новой или legacy-разметке)
    other_new = df[df["actonomy"] == "Other"]["action"].unique()
    other_old = df[df["actonomy_legacy"] == "Other"]["action"].unique()
    all_other = sorted(set(other_new) | set(other_old))
    if all_other:
        print(f"\n⚠️ Инструменты в 'Other':")
        for t in all_other:
            print(f"  - {t}")
    else:
        print("\n✅ Все инструменты классифицированы!")


def run_thoughts_pipeline():
    """
    Читает v_agent_trace_full (role='assistant'), извлекает текст из jsonb-поля
    content и классифицирует мысли rule-based. Сохраняет thoughts_with_taxonomy.csv.

    Дедупликация — единым хелпером dedup_thoughts (ключ
    (chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content))) с
    приоритетом stream_kind native > tool_trace > bridge): разные потоки могут
    дублировать одну историю. is_canary НЕ фильтруем (равномерно по харнесам, идёт
    ковариатой); берутся только попытки с valid_for_scoring IS TRUE.
    """
    engine = create_engine(DB_URL)

    print("Загрузка v_agent_trace_full (role='assistant')...")
    # valid_for_scoring есть только во v_chain_attempts → фильтруем JOIN'ом (1:1 по попытке).
    # content IS NOT NULL — jsonb-проекция; tool_use-only/{} отсеятся в _extract_text.
    sql = """
        SELECT
          f.chain_attempt_id::text AS chain_attempt_id,
          f.step_attempt_id::text AS step_attempt_id,
          f.step_index,
          f.event_order,
          f.trace_stream_id::text AS trace_stream_id,
          f.stream_kind,
          f.harness,
          f.model_identifier,
          f.role,
          f.content,
          f.native_agent_session_key
        FROM v_agent_trace_full f
        JOIN v_chain_attempts c ON c.chain_attempt_id = f.chain_attempt_id
        WHERE f.role = 'assistant'
          AND f.content IS NOT NULL
          AND c.valid_for_scoring IS TRUE
        ORDER BY f.chain_attempt_id, f.step_index, f.trace_stream_id, f.event_order
    """
    df = pd.read_sql(text(sql), engine)
    print(f"Загружено строк с role='assistant': {len(df)}")

    if df.empty:
        print("\n⚠️ НЕТ мыслей в v_agent_trace_full (role='assistant' пуст).")
        return

    # Единый дедуп мыслей (см. dedup_thoughts / canon_content_for_hash):
    # ключ (chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content))),
    # приоритет потока native > tool_trace > bridge > прочие.
    df = dedup_thoughts(df, role="assistant")
    print(f"После дедупликации: {len(df)}")

    print("Извлечение текста из content...")
    df["text"] = df["content"].apply(_extract_text)
    # Служебные токены (NO_REPLY / MEDIA:<файл> / <unk> / <|...|>) → "" (→ Empty, не Other).
    df["text"] = df["text"].apply(_strip_service_text)
    # Единый порог «осмысленности» (is_meaningful_text): непустой, не служебный,
    # len(strip()) > 5. Раньше здесь был сырой df["text"].str.len() > 5 — теперь
    # это одна функция, общая с графом (_thought_type_of).
    df = df[df["text"].apply(is_meaningful_text)].copy()
    print(f"После отсечения пустых: {len(df)}")

    if df.empty:
        print("\n⚠️ Все content пустые после извлечения текста.")
        return

    print("Rule-based классификация мыслей...")
    classified = df["text"].apply(classify_thought).apply(pd.Series)
    df = pd.concat([df.drop(columns=["content"]), classified], axis=1)

    out = "thoughts_with_taxonomy.csv"
    df.to_csv(out, index=False, encoding="utf-8")
    print(f"\n✅ Сохранено в {out}")
    print(f"   Строк: {len(df)}")

    print("\n=== Распределение thought_type ===")
    print(df["thought_type"].value_counts())

    print("\n=== thought_type по harness ===")
    print(df.groupby(["harness", "thought_type"]).size().unstack(fill_value=0))

    print("\n=== Средняя confidence по типу ===")
    print(df.groupby("thought_type")["confidence"].mean().round(2))


def main():
    """
    CLI-точка входа. --mode actions | thoughts | both (по умолчанию both).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--mode",
        choices=["actions", "thoughts", "both"],
        default="both",
        help="actions — разметка действий; thoughts — разбор мыслей; both — оба",
    )
    args = ap.parse_args()

    if not DB_URL:
        print("[error] ATA_DB_URL не задан в .env", file=sys.stderr)
        sys.exit(1)

    if args.mode in ("actions", "both"):
        print("=" * 60)
        print("PIPELINE: ACTIONS")
        print("=" * 60)
        run_actions_pipeline()

    if args.mode in ("thoughts", "both"):
        print("\n" + "=" * 60)
        print("PIPELINE: THOUGHTS")
        print("=" * 60)
        run_thoughts_pipeline()


if __name__ == "__main__":
    main()  