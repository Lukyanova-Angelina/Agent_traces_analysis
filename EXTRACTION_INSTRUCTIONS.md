# EXTRACTION_INSTRUCTIONS — прогон экстракции после фиксов фазы 3

Как пересобрать признаки после закрытия блокеров фазы 3 (фильтр `valid_for_scoring`,
`content` как блоки, fallback аргументов, `\b` в regex, порядок событий, confidence для Other).

Затронутые файлы: `src/agent_traces/taxonomy.py`, `src/agent_traces/graphectory_pipeline.py`,
`src/agent_traces/cpa_full.py`.

> Важно: этот документ — для **ручного запуска пользователем**. Агент эти команды не выполнял
> (в фазе 3 — только `py_compile`). БД агентом не изменяется: все скрипты делают только `SELECT`.

---

## 0. Предусловия

- `.env` в корне репозитория с `ATA_DB_URL` (читается через `python-dotenv`).
  Если переменной нет — задайте вручную:
  `export ATA_DB_URL="postgresql://ata_logs:***@localhost:5432/ata_logs_import"`.
- Пакеты: `pandas`, `numpy`, `networkx`, `sqlalchemy`, `psycopg2-binary`, `python-dotenv`.
- Запускать из корня репозитория (`Agent_traces/`), чтобы CSV легли рядом с прежними артефактами.

---

## 1. Проверка схемы (выполнить первым делом)

Фиксы опираются на факты из «Словаря данных»:
(1) `valid_for_scoring` есть во **`v_chain_attempts`**, но **НЕ** во `v_agent_trace_actions` /
`v_agent_trace_full` — поэтому фильтр валидности в trace-запросах сделан через
`JOIN v_chain_attempts`; (2) `is_canary` теперь **не** фильтруется.

Если схема в вашей БД отличается — запросы упадут; тогда поправьте SQL по факту.

```sql
-- 1.1 valid_for_scoring / is_canary присутствуют во v_chain_attempts
SELECT column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'v_chain_attempts'
  AND column_name IN ('valid_for_scoring', 'is_canary', 'chain_attempt_id')
ORDER BY column_name;
-- ожидаем 3 строки

-- 1.2 у trace-views нет valid_for_scoring, но есть is_canary и ключи
SELECT table_name, column_name
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN ('v_agent_trace_actions', 'v_agent_trace_full')
  AND column_name IN ('valid_for_scoring', 'is_canary',
                      'chain_attempt_id', 'trace_stream_id', 'action')
ORDER BY table_name, column_name;
-- ожидаем: valid_for_scoring отсутствует у обоих views → JOIN обязателен

-- 1.3 объёмы по valid_for_scoring (сколько строк увидит фильтр)
SELECT valid_for_scoring, count(*) AS n
FROM v_chain_attempts GROUP BY 1 ORDER BY 1;
```

Диагностика content (до/после, см. §4):

```sql
-- 1.4 типы content у assistant-событий (сколько tool_use-only)
SELECT harness, b->>'type' AS block_type, count(*) AS n
FROM v_agent_trace_full f
JOIN v_chain_attempts c ON c.chain_attempt_id = f.chain_attempt_id,
     jsonb_array_elements(f.content) AS b
WHERE f.role = 'assistant' AND c.valid_for_scoring IS TRUE
  AND jsonb_typeof(f.content) = 'array'
GROUP BY 1, 2 ORDER BY 1, 3 DESC;

-- 1.5 форма content (array / string / object) по харнесам
SELECT harness, count(*) AS assistant_events,
       sum(CASE WHEN jsonb_typeof(content) = 'array'  THEN 1 ELSE 0 END) AS array_content,
       sum(CASE WHEN jsonb_typeof(content) = 'string' THEN 1 ELSE 0 END) AS string_content,
       sum(CASE WHEN jsonb_typeof(content) = 'object' THEN 1 ELSE 0 END) AS object_content
FROM v_agent_trace_full f
JOIN v_chain_attempts c ON c.chain_attempt_id = f.chain_attempt_id
WHERE f.role = 'assistant' AND c.valid_for_scoring IS TRUE
GROUP BY harness ORDER BY assistant_events DESC;
```

---

## 2. Запуск

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces

# 2.1 Действия + мысли (both — по умолчанию)
python src/agent_traces/taxonomy.py --mode both
#   → actions_with_taxonomy.csv, thoughts_with_taxonomy.csv (в CWD)
#   отдельно: --mode actions | --mode thoughts

# 2.2 Граф: сначала сухая проверка, потом малый прогон
python src/agent_traces/graphectory_pipeline.py --dry-run --limit 5   # сколько попыток будет обработано
python src/agent_traces/graphectory_pipeline.py --limit 20            # проверка на 20 попытках
python src/agent_traces/graphectory_pipeline.py                       # полный прогон → chain_features.csv

# 2.3 CPA (опционально, требует CPA_API_KEY) — читает уже отфильтрованный chain_features.csv
python src/agent_traces/cpa_full.py extract --chains chain_features.csv --out episodes.csv
```

Флаги графа: `--resume` (докачать после прерывания), `--out PATH`, `--overwrite`,
`--no-full` (без результатов/реплик), `--thoughts` (узлы реплик, нужен full), `--include-empty`.
Флаг `--include-canary` **удалён** — канарейки теперь всегда включаются (см. §5).

---

## 3. Что должно появиться в output

**`actions_with_taxonomy.csv`** — по строке на согласованное действие:
`chain_attempt_id, step_attempt_id, step_index, event_order, action, arguments, action_status,
harness, model_identifier, actonomy_legacy, actonomy, subaction, coala`.
- Строк стало **меньше**: отсечены невалидные попытки (`valid_for_scoring IS NOT TRUE`).
- `Other` среди инструментов — только реально неизвестные имена (виден в консоли).

**`thoughts_with_taxonomy.csv`** — по строке на мысль:
`chain_attempt_id, step_attempt_id, step_index, event_order, trace_stream_id, stream_kind, harness,
model_identifier, role, native_agent_session_key, text, thought_type, matched, confidence, first_sentence`.
- Строк стало **меньше**: tool_use-only / не-текстовый `content` теперь даёт `""` и отсекается
  фильтром `len(text) > 5` (это ~90% прежних ложных `Other`).
- Доля `Other` должна **сильно упасть** (см. §4).
- `confidence` для `Other` теперь `0.0` (было фиксированное 0.3).

**`chain_features.csv`** — по строке на попытку, ~60 признаков + метаданные `harness/model_identifier/status`.
- Попыток стало меньше (только `valid_for_scoring IS TRUE`, **включая** канарейки).
- Группы X/E/P/V немного меняются: `bash/exec/terminal` с командой чтения (`ls/cat/grep/...`) теперь
  `X`, а не `E` (fallback `command`/`cmd`/`script` + `\b`).

---

## 4. Как проверить, что `Other` уменьшился (метрика «до/после»)

Процедура на `thoughts_with_taxonomy.csv` (текущий файл — это «до»):

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces

cp thoughts_with_taxonomy.csv thoughts_with_taxonomy.before.csv   # «до»
python src/agent_traces/taxonomy.py --mode thoughts               # «после»

python - <<'PY'
import pandas as pd
b = pd.read_csv("thoughts_with_taxonomy.before.csv")
a = pd.read_csv("thoughts_with_taxonomy.csv")
print("rows before / after:", len(b), "/", len(a))
print("Other share before:", round((b.thought_type == "Other").mean(), 3))
print("Other share after :", round((a.thought_type == "Other").mean(), 3))
print("\nOther по harness (после):")
print(a.groupby("harness").thought_type.apply(lambda s: round((s == "Other").mean(), 3)))
print("\nconfidence Other (после) — должно быть 0.0:")
print(a.loc[a.thought_type == "Other", "confidence"].describe())
PY
```

Ожидание (замеры фазы 1): «до» `Other` ≈ **0.53**; «после» — существенно ниже, в первую очередь за счёт
харнесов с tool_use-only (`openclaw` ≈ 0.76 → ближе к остальным). Строк «после» меньше, чем «до».

---

## 5. Предупреждения

- **Время.** `taxonomy.py --mode both` на полном объёме читает десятки тысяч строк из двух views и
  пишет `thoughts_with_taxonomy.csv` ≈ 57 МБ — минуты и заметная память. Граф (`graphectory`) идёт
  чанками по `--chunk-chains` (по умолчанию 200) и на полном объёме может считаться долго; безопаснее
  запускать в фоне с `--resume`.
- **БД не изменяется.** Все скрипты делают только `SELECT`; схема не меняется. `ATA_DB_URL` из `.env`.
- **Внутри агента не запускать.** Команды выполняет пользователь в терминале. Агент в фазе 3 запускал
  только `python -m py_compile`.
- **Канарейки.** Фильтр `is_canary` убран: канареечные попытки входят в выборку. Отдельная колонка
  `is_canary` в CSV **пока не добавлена** — это шаг фазы 4.
- **Схема.** Если запрос падает на `valid_for_scoring` — сначала выполните §1 и поправьте JOIN.
- **`experiments/00_explore.py:19`** — вспомогательный скрипт разведки, всё ещё содержит
  `is_canary IS FALSE` (вне трёх файлов фазы 3). На экстракцию baseline не влияет; почистить можно отдельно.

