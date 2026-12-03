# PROJECT_CONTEXT — классификация трейсов агентов (SberAgentTaskArena)

## 1. Что за проект

Бенчмарк оценивает, как связка **harness × model** (агент) выполняет задачи по обработке файлов.
Домены сейчас: **Excel (.xlsx)** и **Docs (.docx)**. PowerPoint — позже.

Внутри бенчмарка — **цепочки заданий**. В каждом шаге цепочки есть:
- сама задача,
- контекст из прошлого шага,
- контекст, передаваемый в следующий шаг.

**Память агента между шагами не сохраняется** → анализируем трейсы внутри каждого шага отдельно.
Текст задач и контекст в классификации **не используем** — только трейсы (действия, мысли, результаты).

Харнесы в данных: `hermes`, `opencode`, `openclaw`, `ouroboros`, `direct_mcp`, `unknown`.
Модели: GigaChat-2-Max, GLM, DeepSeek (`deepseek/deepseek-v4-flash`), Kimi, Llama, Qwen (`qwen/qwen3.5-9b`), `openai/gpt-4.1-nano` и др.

## 2. Данные

PostgreSQL, доступ через `ATA_DB_URL` (или `.env`). Полный словарь данных — отдельный файл в проекте (см. «Словарь данных ATA PostgreSQL»); агент обязан прочитать его целиком.

**Таблицы (не view):** `chain_attempts`, `step_attempts`, `chain_steps`, `chain_versions`, `dataset_chains`, `dataset_versions`, `trace_streams`, `trace_events`, `model_calls`, `model_versions`, `harness_versions`, `runs`, `run_harnesses`, `run_datasets`, `run_evaluations`, `evaluations`, `metric_values`, `definition_files`, `file_objects`, `binary_objects`, `object_chunks`, `object_links`, `workspace_snapshots`, `snapshot_files`, `source_archives`, `source_entries`, `evidence_gaps`, `evidence_links`, `attempt_selection`, `step_dependencies`, `step_versions`.

**Views, с которыми работает код:** `v_agent_trace_actions`, `v_agent_trace_full`. Дополнительно в коде упоминаются `v_chain_attempts` и `v_trace_index` — **сверить по факту**, описаны ли они в словаре; если нет — уточнить, что это, прежде чем фильтровать по ним.

## 2.1 Словарь данных — источник истины

В проекте есть полный **«Словарь данных ATA PostgreSQL»** (все таблицы, все views, типы, семантика, что значит NULL). Агент обязан прочитать его целиком до ревью кода и опираться на него, а не на догадки о схеме.

Views, доступные в БД (полный список — в словаре):
- **Трейсы:** `v_agent_trace_actions`, `v_agent_trace_full`, `v_trace_events`, `v_trace_index` (тут `stream_kind`).
- **Попытки и шаги:** `v_chain_attempts`, `v_step_attempts`.
- **Наборы:** `v_datasets`, `v_dataset_splits`, `v_dataset_steps`, `v_definition_files`.
- **Модели и прогоны:** `v_models`, `v_runs`, `v_runs_research`, `v_harness_metrics`.
- **Запросы/prompt'ы:** `v_task_prompts`, `v_captured_requests`.
- **Прочее:** `v_errors`, `v_files`, `v_evidence_gaps`, `v_evaluation_provenance`, `v_import_status`.

**`v_trace_index`** содержит `stream_kind`, `step_attempt_id`, `chain_attempt_id`, `trace_stream_id` — это официальный путь отделить `native` от `tool_trace`/`bridge` для `v_agent_trace_actions` (сам `v_agent_trace_actions` `stream_kind` не содержит).
## 3. Три формализации цепочки действий

Классифицируем **не отдельные вызовы**, а **всю цепочку**. Классификация — **в связке harness × model**.
Признаки, специфичные для конкретного харнеса (например, «характерные вызовы инструментов»), **специально не выносятся** — иначе классифицируем харнес, а не поведение.

### 3.1 Таксономия инструментов и мыслей (`taxonomy.py`)

**Действия.** ~110 сырых имён инструментов → три уровня детализации: **3 / 10 / 46** категорий.
Для каждого вызова есть три представления:
- `actonomy_legacy` — 10 категорий Act-ONOMY v1 (Retrieval / Grounding / Executing / …);
- `actonomy` + `subaction` — Act-ONOMY-совместимая + sub-action;
- `coala` — CoALA v2 (Memory → Internal, Retrieval → External, точечные override).

«Обманчивые» инструменты уточняются по аргументам (`bash`/`exec`/`terminal`, `browser`, `read` с `command`, `office_officecli`).
Выход: `actions_with_taxonomy.csv` + распределения + проверки консистентности.

**Мысли.** Из `content` (`role='assistant'`) rule-based по regex: `Reflecting` / `Planning` / `Reasoning` / `Other` / `Empty`.
Дедупликация по `(chain_attempt_id, step_attempt_id, event_order)` с приоритетом `stream_kind`: `native > tool_trace > bridge`.
Выход: `thoughts_with_taxonomy.csv` + распределение по harness + средняя `confidence`.

Режимы: `--mode actions | thoughts | both`.

**Известная проблема:** почти половина мыслей попадает в `Other`. Причины-кандидаты — английские regex при русских ответах моделей, слишком узкие паттерны, приоритет `Reflecting > Planning > Reasoning`. Нужно диагностировать и предложить baseline получше.

### 3.2 Графовое представление (`graphectory_pipeline.py`, «Graphectory»)

Идея: *Process-Centric Analysis of Agentic Software Systems* (arXiv:2512.02393). Реализовано частично.

Для каждой попытки цепочки строится `networkx.MultiDiGraph`:
- узлы: `action` (вызов инструмента + статус + объект + аргументы), `result` (роль `tool`, связь по `tool_call_id`, приоритет `native > tool_trace > bridge`), `thought` (реплика ассистента, только с `--thoughts`);
- рёбра: `next`, `parallel`, `cross_stream`, `same_object`, `retry`, `call_result`, `thought_leads_to`.

Считается ~60 признаков: размер/состав, статусы, повторы, структура графа (`graph_depth`, `branching_*`, `n_parallel_blocks`, `n_sessions`, `n_step_switches`, `n_execution_chains`, …), последовательность (`transition_entropy`, `xepv_sequence`, `frac_*` биграммы), группы X/E/P/V, мысли (`n_planning_thoughts`, `frac_planning_thoughts`, …), метаданные и исход из `v_chain_attempts`.
Выход: одна строка на попытку → `chain_features.csv`.

Флаги: `--full`, `--no-full`, `--thoughts`, `--limit`, `--offset`, `--resume`, `--overwrite`, `--chunk-chains`, `--include-empty`, `--include-canary`, `--dry-run`, `--out`.

Известные ограничения (исправить до использования признаков):
1. `n_cycles` всегда 0 (нет структурных рёбер) — переименовать или заменить.
2. Нет фильтра `stream_kind = 'native'` → дубли завышают `n_actions` и частоты.
3. Нет фильтра `valid_for_scoring`.
4. Группы X/E/P/V по префиксам имён — грубо.
5. Английские ключевые слова для мыслей.
6. Неполный список статусов ошибок (`model_error`, `invalid_telemetry` → `other`).
7. Фазы L/P/V из статьи не реализованы, заменены X/E/P/V.
8. Langutory с run-length не построен.
9. Сиротские колонки-заглушки в `FIELDS`.

### 3.3 CPA — процедурная регуляция (`cpa_full.py`)

Идея: *Canonical Procedural Actions* (arXiv:2609.24264). CPA = наблюдаемая процедурная функция с полями: цель, выход, изменение состояния, предусловия; привязана к **якорю** — первому событию, реализующему функцию.

В пилоте: подряд идущие вызовы с одинаковыми `(инструмент, объект, шаг)` схлопываются в **эпизоды** (например, 10 вызовов одного инструмента → 1 процедурная задача).
Подкоманды: `extract` → `episodes.csv`; `sample` → `sample.csv` / `pilot.csv`; `label` → `proposals.jsonl` (LLM предлагает метку и 4 поля или воздерживается); `consolidate` → `codebook.json` / `labelled.csv`; `report`; `agreement` (формула A из статьи).
Конфиг: `ATA_DB_URL`, `CPA_API_KEY`, `CPA_API_BASE`, `CPA_MODEL`, `CPA_TEMPERATURE`.

**Проблема масштаба:** на БД 30 ГБ прогон проходит, на обновлённой 140 ГБ — не тянет. Рассматривается вариант LLM-агентов для авторазметки процедурных задач.

Что нужно поправить (по приоритету): фильтр `stream_kind='native'`; `valid_for_scoring IS TRUE` + `is_canary=false`; таблица «имя инструмента → семейство» (`excel_*`, `filesystem_*`, `docx_*`, `office_officecli`, `openclaw`, `ouroboros`, `direct_mcp`); парная стратификация `(dataset_task_id, harness)`; нативные вызовы вместо bridge-маркеров OpenClaw; поднять/снять клиппинг аргументов (сейчас 400 симв.); якоря в сообщениях ассистента (сейчас только вызовы инструментов); детерминированный baseline до LLM; `agreement` по якорям, а не по эпизодам; температура > 0 для второго прогона; журнал решений по словарю + заморозка на части задач; сверка колонок `v_agent_trace_actions` со словарём данных.

## 4. Сквозные проблемы (касаются всех трёх пайплайнов)

1. **Дубли потоков** — фильтр `stream_kind='native'` отсутствует в `taxonomy.py`, `cpa_full.py`, `graphectory_pipeline.py`. Один вызов может считаться несколько раз.
2. **Невалидные попытки** — нет фильтра `chain_attempts.valid_for_scoring IS TRUE`; `is_canary` заявлен в docstring, но в SQL не фильтруется.
3. **Ключи аргументов различаются по моделям** — код читает только `command`; у Qwen/Llama/GigaChat может быть `cmd`, `script` или строка JSON.
4. **Мысли на русском** — английские regex → масса `Other`. Проверить долю кириллицы.
5. **Утечка задач** — одна задача идёт в 5 средах; делить train/test по `dataset_task_id`.
6. **Regex без границ слов** — `"cat "` матчит `concat `, `"ls "` — `tools `, `"find "` — `refind `.
7. **Словарь CoALA** — legacy-дубль `ACTONOMY_TO_COALA` удалён при очистке; остался один `ACTONOMY_TO_coala`, риск «использовать не тот» снят.
8. **Пустой вход** — распаковка `t[0]`/`t[1]` падает; нужен ранний выход.
9. **Порядок событий** — `ORDER BY event_order` без `trace_stream_id` не даёт строгого порядка.
10. **Мало данных по связкам** — есть связки с <5 мыслями (hermes/GigaChat-2-Max — 4, opencode/deepseek-v4-flash — 1, opencode/qwen3.5-9b — 2, unknown/GigaChat-2-Max — 4, unknown/gpt-4.1-nano — 1).

## 5. Статус

- Формализации (таксономия, граф, CPA) — в разной степени готовности, есть блокирующие баги (см. выше).
- **Классификация ещё не начата.** Нужен **самый базовый** baseline.
- Ранее в репозитории было много дублирующегося/устаревшего кода. В фазе 2 вычищены `extract_traces.py`, root `taxonomy.py`, `agent_research_pipeline.py` и `CPA/*` (кроме `cpa_analysis.py`); третий словарь категорий инструментов (`TaxonomyMapper`) удалён — осталась SQL-view `NEW_v_action_categories`.

## 6. Цели на текущий этап

1. Агент читает проект целиком, находит **дубли и устаревшие файлы**, строит карту.
2. Проверяет **логическую согласованность** кода и документации (сверить `PROJECT_CONTEXT`, три .md-описания, код).
3. Предлагает **план базовой классификации** цепочек в связке harness × model по одной (или комбинации) из трёх формализаций — с учётом сквозных проблем.
4. Отдельно разбирает, почему ~половина мыслей уходит в `Other`, и что даёт минимальный рабочий baseline для мыслей.