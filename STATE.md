# STATE

## Фаза
1. Аудит

## Статус
completed

## Что сделано
- Аудит кода и документации (карта файлов, дубли, логическая согласованность).
- Диагностика «половина мыслей = Other» с замерами по `thoughts_with_taxonomy.csv`.
- План baseline (harness × model).
- План очистки кода (A/B/C/D).
- Ответы на Q1–Q6.

## Ключевые решения
- Фильтр `stream_kind='native'` не нужен: `v_agent_trace_actions` дедуплицирован (`action_source` = объединение источников; в фичи baseline не идёт).
- Фильтр выборки = только `valid_for_scoring IS TRUE`; `is_canary` не исключаем (равномерно, ковариата + отдельная валидация на canary).
- Baseline — два независимых трека: `harness` (5 классов, парно по `dataset_task_id`) и `model_family` (GigaChat-3.5 / stealth-ox-alpha / glm / остальное). Связку `harness × model` как один класс не берём.
- Мысли: `tool_use`-only и не-текстовый `content` → `Empty`, не `Other`; русские паттерны/LLM — не сейчас; отдельный источник мыслей для openclaw — gap.
- Правило: файлы с ключами/токенами и окружение не читать.
- Успех/неуспех (`task_score`, `full_pass`) — доп. анализ, не основной baseline.

## Открытые вопросы (нужен ответ пользователя)
- Q5 (C и D): `codebook_v0.5.json` (C) и `cpa_analysis.py`, `diag.py`, `00_explore.py`, `docs/table_relationships.txt`, `3_coursework.pdf` (D) — отложены, отдельным решением.
- Q4 (gap): отдельный источник мыслей для openclaw.
- Q1-уточнение: закрыт (native-фильтр не нужен).

## Что дальше (следующая фаза)
- Фаза 2 — очистка (A+B), отдельным чатом. Перед ней пользователь создаёт страховочный тег `backup/pre-cleanup-YYYYMMDD`.

## Артефакты
- AUDIT_REPORT.md — разделы 3–5 (карта, согласованность, диагностика Other).
- BASELINE_PLAN.md — план baseline (раздел 6).
- CLEANUP_PLAN.md — план очистки A/B/C/D (раздел 7).
- STATE.md — этот файл.
