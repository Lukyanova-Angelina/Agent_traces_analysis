# AUDIT_REPORT — фаза 1 (аудит)

Дата: 2026-12-03. Разделы 3–5 отчёта фазы 1.
Промпт-документ в репозитории называется `AGENT_PROMT.md` (без второй «P»); ссылки на «AGENT_PROMPT.md» — тот же файл.
Ограничения фазы: MCP не запускался (конфигов в проекте нет), к БД не подключались, SQL — только предложения, файлы проекта не менялись. Замеры §3.5 сделаны по существующему артефакту `thoughts_with_taxonomy.csv` (read-only агрегаты).

---

## 3. Карта файлов и дубли

### 3.1. Активный код

| Файл | Что делает | Кто ссылается | Статус |
|---|---|---|---|
| `src/agent_traces/taxonomy.py` | Действия (legacy + `actonomy`/`subaction` + `coala`) и мысли (rule-based). Режимы `--mode`, `--compare` | `README_taxonomy.md`, `README.md:24,49` | активный (есть баги) |
| `src/agent_traces/graphectory_pipeline.py` | Граф по попытке (`nx.MultiDiGraph`) → `chain_features.csv` | `README_graphtectory.md`, `README.md:25` | активный (черновик, баги) |
| `src/agent_traces/cpa_full.py` | CPA: `extract/sample/label/consolidate/report/agreement` | `README_cpa.md` | активный (пилот) |
| `src/agent_traces/experiments/00_explore.py` | Разведка БД → `run_output/explore.txt` | нигде | вспомогательный |
| `diag.py` (root) | Анализ CSV-выходов таксономии | `graphectory_pipeline.py:198` (комментарий); файл в `.gitignore` (`*diag.py`) | вспомогательный, не в git |

### 3.2. Дубли по смыслу

| Дубль | Против чего | Комментарий |
|---|---|---|
| `taxonomy.py` (root) | `src/agent_traces/taxonomy.py` | Старая версия: только действия, нет `subaction`, нет legacy-колонок, нет мыслей; категория `"Execution"` вместо `"Executing"`. Импортов ни у кого нет |
| `CPA/cpa.py`, `CPA/cpa_preparing_data.py`, `CPA/cpa_opeai.py`, `CPA/cpa_consolidate.py` | `src/agent_traces/cpa_full.py` | Разбитый на файлы CPA-пайплайн; `cpa_full.py` повторяет все подкоманды |
| Три словаря категорий инструментов | — | (1) `taxonomy.py: ACTION_TO_ACTONOMY/ACTION_TO_SUBACTION`; (2) `graphectory_pipeline.py: _X/_E/_P/_V + tool_to_group`; (3) `agent_research_pipeline.py: TaxonomyMapper` и SQL-view `NEW_v_action_categories` |
| Два словаря CoALA | — | `src/agent_traces/taxonomy.py:100 ACTONOMY_TO_COALA` (legacy) vs `:253 ACTONOMY_TO_coala` (новый) |
| `chain_features_full.csv`, `chain_featuress.csv`, `chain_features_v4.csv` | — | Три версии одного граф-выхода (root, все под `.gitignore`) |
| `codebook_v0.5.json` | `codebook_v0.6.json` | v0.5 вытеснен v0.6 |

### 3.3. Дубли/расхождения в документации

- «Словарь данных» (`data/raw/DATA_DICTIONARY.md`) и `data/raw/README_бенчмарк.md` **вне git**: `.gitignore` игнорирует `data/raw/*`. Это «источник истины», но он не версионируется.
- Ограничения и «что починить» продублированы в `PROJECT_CONTEXT.md` (§3–4), `README.md`, `README_taxonomy.md`, `README_cpa.md`, `README_graphtectory.md` — с расхождениями (см. §4).
- `README.md:25` ссылается на `README_graph.md`, `README.md:26` — на «`README.md` в папке CPA»; таких файлов нет (реально `README_graphtectory.md`, `README_cpa.md`).
- `AGENT_PROMT.md:58`, `PROJECT_CONTEXT.md:118`, `README_graphtectory.md:122` упоминают `build_features_taxonomy`, которого в репозитории нет.
- Имя промпта расходится: текст `AGENT_PROMPT.md` vs файл `AGENT_PROMT.md`.

### 3.4. Скрипты «битые/мусорные»

- `agent_research_pipeline.py` — не упоминается нигде; сломан: `fetch_chain_attempts` селектит `run_id` (`:53`), которого нет во `v_chain_attempts` (там `original_run_id`) → запрос упадёт.
- `SQL/roles.sql`, `SQL/tasksa_types.sql`, `SQL/types_of_tasks.sql` (пустой), `SQL/01_exploration.sql`, `SELECT.sql`, `SELECT table_schema, table_name, table_t.sql` — черновые запросы.
- `SQL/new_categories_actions.sql` — **не мусор**: создаёт `NEW_v_action_categories` (используется `.clinerules`, `agent_research_pipeline.py:62`, `00_explore.py:30`).

## 4. Логическая согласованность (файл:строка → проблема → критичность)

### 4.1. Сквозные проверки

| # | Пункт | Факт по коду | Статус/критичность |
|---|---|---|---|
| 1 | `stream_kind='native'` в действиях | `src/agent_traces/taxonomy.py:562` (actions), `graphectory_pipeline.py:95-106`, `cpa_full.py:60-66`, `CPA/cpa.py:30-51` — фильтра нет. В `v_agent_trace_actions` столбца `stream_kind` нет (словарь `DATA_DICTIONARY.md:671+`) | **РЕШЕНО: фильтр не нужен.** `v_agent_trace_actions` уже дедуплицирован (дублей `(step_attempt_id, tool_call_id)` нет). `action_source` = объединение источников (canonical / native_supplement / canonical_with_native_arguments), а не дубли. Используем все три категории; фильтр `stream_kind` не применяем |
| 2 | Мысли: `stream_kind` | `src/agent_traces/taxonomy.py:694-727` — читает `stream_kind`, дедуп по приоритету `native>tool_trace>bridge`. В `thoughts_with_taxonomy.csv` остались только `native` (73 509). Ключ дедупа `(chain_attempt_id, step_attempt_id, event_order, role)` без `trace_stream_id` (`:722-727`) | важно (риск схлопывания различающихся событий) |
| 3 | `valid_for_scoring` / `is_canary` из views, не выдуманы | Колонки реальны (`chain_attempts:52`, `v_chain_attempts:804`). Ни один SQL не фильтрует `valid_for_scoring`. `is_canary` фильтруется только в `graphectory_pipeline.py:89` | **РЕШЕНО: фильтр = только `valid_for_scoring IS TRUE`.** `is_canary` не исключаем (распределение равномерное, 0.7–2.3% на харнес); идёт ковариатой + отдельная валидация на canary-подмножестве |
| 4 | `arguments` fallback `command`/`cmd`/`script`/JSON | Везде читается только `.get("command")`: `taxonomy.py:304,353`, `graphectory_pipeline.py:174`, `cpa_full.py:131`, `CPA/cpa.py:90` | блокер (fallback не реализован) |
| 5 | `content` как массив блоков | `src/agent_traces/taxonomy.py:515-547 _extract_text` умеет list-of-blocks и dict `{text\|parts\|content}`; но ветка «не текст» делает `json.dumps(b)[:300]` (`:542-543`), а строку-JSON возвращает как есть (`:524-525`) → §5 | важно (искажает мысли) |
| 6 | `tool_use`-only → `Empty`, не `Other` | Сейчас → `Other` (подтверждено замерами §5) | **РЕШЕНО: чинить — tool_use-only и прочий не-текстовый `content` → `Empty`** (фаза 4) |
| 7 | `native_agent_session_key`/`parent_agent_session_key` | `native_agent_session_key` читается (`taxonomy.py:706`, `graphectory_pipeline.py:116`); `parent_agent_session_key` не обрабатывается нигде | gap |
| 8 | Regex по мыслям английские; доля кириллицы | Английские (`taxonomy.py:440-465`, `graphectory_pipeline.py:273-283`). Доля кириллицы ≈ 0.6% (замер) | гипотеза «русские мысли» не подтвердилась; причина `Other` — другая (§5) |
| 9 | Границы слов `\b` в правилах по командам | Нет: `any(x in cmd for x in ["ls ","cat ","find "])` (`taxonomy.py:309,356`, root `taxonomy.py:119`) → ловит `concat `, `tools `, `refind ` | важно |
| 10 | Сортировка `event_order` без `trace_stream_id`; `action_block_index` | root `taxonomy.py:165` и src `taxonomy.py:567`: `ORDER BY ... event_order` без `trace_stream_id`. `action_block_index` в графе как sub-order (`graphectory_pipeline.py:407-408`) — ок | важно |
| 11 | `v_harness_metrics` для парной стратификации | Не используется | gap |
| 12 | `v_dataset_splits`/`split` (public/private/unknown) | Не используется | gap |
| 13 | train/test по `dataset_task_id` | В `classification/classification.md` не заложено; `README.md:38` упоминает; в коде нет | блокер для оценки |
| 14 | Два словаря CoALA | Есть (`taxonomy.py:100` vs `:253`) | важно |
| 15 | Ранний выход на пустом входе | src `taxonomy.py:585-586` при пустом df не падает; мысли — ранние выходы (`:715-717,735-737`) | воспроизводимого падения нет — пункт устарел |

### 4.2. По пайплайнам

- **`taxonomy.py` (src).** Колонки соответствуют `README_taxonomy.md` (`:574-591`); `--compare` работает (`:655-665`); `confidence` для `Other` = 0.3 (`:498`). Действия — без `stream_kind` (решено: не нужен) и без `valid_for_scoring` (нужен). Мысли — `stream_kind` есть. Критичность: важно.
- **`cpa_full.py`.** Подкоманды совпадают с `README_cpa.md`. `agreement` по `(chain_attempt_id, episode_id, label)` (`:384-395`), не по якорям. `TEMP` по умолчанию 0 (`:33`). Нет `valid_for_scoring`. Критичность: блокер для выводов CPA.
- **`graphectory_pipeline.py`.** `n_cycles` по-прежнему 0 (`:638-645`: `simple_cycles` по графу, где все рёбра вперёд). `FIELDS` со строками-заглушками (`:56,73,75`). Три словаря групп. Рёбра: `next`, `cross_stream`, `parallel`, `call_result`, `same_object`, `retry`, `thought_leads_to`. `stream_kind` — только для выбора результата (`:440`); нет `valid_for_scoring`; `step_status='not_started'` не учтён. Критичность: важно/блокер (для признаков).

### 4.3. Между пайплайнами

- Понятия едины (`chain_attempt_id`/`step_attempt_id`); CPA добавляет «эпизод» (другой уровень агрегации).
- Словари инструментов не синхронны: напр. `message` → `Communication`/`Grounding` в таксономии, но `E` в графе; `todo` → `Memory` (таксономия) но `P` (граф); `question` → `Communication` (таксономия) но `X` (граф, `_X_EXACT`).
- Дефолты: обрезка аргументов 300 и 400 симв. (`cpa_full.py:170,247`), в статье 110; в таксономии обрезки нет. Дефолтов `stream_kind`/`valid_for_scoring` нет.

## 5. Диагностика «половина мыслей = Other»

**Источник данных:** существующий артефакт `thoughts_with_taxonomy.csv` (read-only агрегаты, без БД). Физически 195 873 строки, записей — 73 509 (в `text` есть переводы строк).

**Факты (замеры):**
- `thought_type`: **Other 38 943 (53%)**, Reasoning 17 645, Reflecting 10 737, Planning 6 184.
- Доля кириллицы во всех мыслях — **0.006 (0.6%)**. Гипотеза «английские regex при русских ответах» **не подтверждается** (вопреки `PROJECT_CONTEXT.md:63`, `README.md:43`).
- Доля `Other` по харнесам: **openclaw 0.764**, unknown 0.538, hermes 0.461, **opencode 0.001**.
- Доля `Other` по моделям: `openai/gpt-4.1-nano` 1.0; `meta-llama/llama-3.1-8b` 0.79; `GigaChat-3.5-432B` 0.68; `GigaChat-2-Max` 0.25; `qwen/qwen3.5-9b` 0.0.
- Среди `Other` — **90.7% начинаются с `{` или `[`**, средняя длина 255 символов. Примеры: `{"id":"call_...","name":"read","type":"toolCall","arguments":{...}}`, `{"...","name":"sessions_yield","type":"toolCall"...}`, `NO_REPLY`.

**Механизм (подтверждён кодом):** `v_agent_trace_full.content` для части харнесов (openclaw, gpt-4.1-nano, llama) — это сериализованный объект вызова инструмента. В `_extract_text` он приходит либо строкой-JSON (`src/agent_traces/taxonomy.py:524-525` — возвращает как есть), либо блоком без `text` (`:542-543` → `json.dumps(...)[:300]`). Это **не мысль**, но попадает в классификатор, не матчит английские паттерны → `Other`. Т.е. «половина Other» — в основном **артефакт извлечения текста (tool_use-only)**, а не отсутствие рефлексии.

**Вклад компонент в `Other`:**
- tool_use-only / JSON-дамп — ≈ 90.7% (≈35.3k) — главная причина;
- реально короткие/несовпавшие тексты — ≈ 9% (≈3.6k);
- пустые — отсекаются (`text.len()>5`, `:732`; пустое даёт `Empty`, `:475-481`).

**Что не проверено (нужен доступ к БД)** — предложенные SQL (не выполнялись):

```sql
SELECT harness,
       count(*) AS assistant_events,
       sum(CASE WHEN jsonb_typeof(content)='array' THEN 1 ELSE 0 END) AS array_content,
       sum(CASE WHEN content::text LIKE '%"type": "toolCall"%'
                 OR content::text LIKE '%"type":"toolCall"%'
                 OR content::text LIKE '%tool_use%' THEN 1 ELSE 0 END) AS toolcall_like
FROM v_agent_trace_full WHERE role='assistant' GROUP BY harness;

SELECT harness, b->>'type' AS block_type, count(*)
FROM v_agent_trace_full, jsonb_array_elements(content) AS b
WHERE role='assistant' AND jsonb_typeof(content)='array'
GROUP BY 1,2 ORDER BY 1,3 DESC;
```

**Варианты фикса:**
1. **Строго текстовые блоки (решение).** В `_extract_text` собирать только `type=='text'`; при отсутствии текстовых блоков → `""` → `Empty`, а такие события не считать мыслями. Плюс: убирает ~90% ложных `Other`. Минус: реальных мыслей меньше.
2. Русские паттерны + fallback (эмбеддинги/LLM). Сейчас кириллицы 0.6% → эффект мал; **не сейчас**.
3. Дедуп с `trace_stream_id` в ключе (`:722-727`). Плюс: не терять различающиеся события. Минус: возможные дубли native/tool_trace.

**Решение по Q4:** достаточно фикса №1 (tool_use-only и прочий не-текстовый `content` → `Empty`, не `Other`). Русские паттерны/LLM — не сейчас. Отдельный источник мыслей для openclaw — отдельная задача на будущее (gap).

**Влияние на классификацию:** без фикса признак «доля Planning/Reflecting» шумит (для openclaw сигнал уезжает в `Other`), и классификатор может «угадывать харнес» по доле `Other` — это артефакт импорта, а не поведение.


