# RECON — `features_compact_all.parquet`

Разведочный отчёт. **Только чтение:** pipeline не запускался, модели не обучались,
БД не использовалась, `.env` не читался, ничего не коммитилось и не перезаписывалось.
Паркет читался через `duckdb` + стриминг `pyarrow` (pyarrow-движка в `.venv` проекта нет —
это его обычное состояние; см. `build_features.py`), полная загрузка в pandas
**намеренно не выполнялась** (файл слишком тяжёлый, см. §1/§2).

## 1. Файл

| поле | значение |
|---|---|
| путь | `data_postgres/features_compact_all.parquet` |
| найдено файлов с таким именем | **1** (только в `data_postgres/`; в корне и `data/`/`data/processed/` нет) |
| размер | 2 396 264 730 байт ≈ **2.23 ГиБ** (2.4 ГБ) |
| mtime | 2026-12-08 13:56:01 +0300 |
| фигура | **17 857 строк × 20 колонок** |
| git | не отслеживается (`data_postgres/` целиком в `??`) |
| как создан | `data_postgres/assemble_actions_chunked.py` (см. `assemble_all.log`: 17 857 файлов `missing_parts/*.jsonl.gz` → LEFT JOIN `v_chain_attempts.csv`) |

> Скрипт-генератор (`assemble_actions_chunked.py`) собирает по одному ряду на
> `chain_attempt_id`: `actions_json` (сериализованный список действий), `n_actions`,
> `has_actions` — и присоединяет метаданные из `v_chain_attempts.csv`. Это и есть
> «compact»: сырые действия упакованы в одну строку JSON на попытку.

## 2. Схема (полная таблица)

Все 20 колонок (ничего не сокращено). `n_null`/`%null` и `uniq` — по всем 17 857 строкам.

| # | колонка | dtype (duckdb) | n_unique | n_null | %null | 3 примера непустых |
|---|---|---|---|---|---|---|
| 1 | `chain_attempt_id` | VARCHAR | 17 857 | 0 | 0.0% | `0000f8c8-3244-5074-…`, `0006a571-723b-55c3-…`, `000a0190-9f3d-5db3-…` |
| 2 | `actions_json` | VARCHAR | ≈17 857 | 0 | 0.0% | `[{"seq":1,"order":1,"outcome":"confirmed_success",…` (avg ≈1.04 МБ/строка, max 226 МБ) |
| 3 | `n_actions` | BIGINT | 328 | 0 | 0.0% | `4`, `1`, `1` |
| 4 | `has_actions` | BOOLEAN | 2 | 0 | 0.0% | `True`, `False` |
| 5 | `valid_for_scoring` | VARCHAR | 2 | 1 444 | 8.1% | `t`, `f`, `t` |
| 6 | `harness` | VARCHAR | 6 | 0 | 0.0% | `direct_mcp`, `opencode`, `openclaw` |
| 7 | `model_identifier` | VARCHAR | 24 | 0 | 0.0% | `deepseek/deepseek-v4.1-flash-1017`, `GigaChat-3.5-432B-A28B` |
| 8 | `status` | VARCHAR | 9 | 0 | 0.0% | `model_failure`, `invalid_telemetry`, `completed` |
| 9 | `full_pass` | VARCHAR | 2 | 6 810 | 38.1% | `f`, `f`, `t` |
| 10 | `task_score` | DOUBLE | 314 | 6 763 | 37.9% | `0.5`, `0.0`, `1.0` |
| 11 | `chain_completed_fraction` | DOUBLE | 4 | 16 847 | 94.3% | `1.0`, `0.5`, `0.75` |
| 12 | `expected_step_count` | BIGINT | 4 | 0 | 0.0% | `4`, `4`, `4` |
| 13 | `completed_step_count` | DOUBLE | 4 | 1 644 | 9.2% | `3.0`, `1.0`, `2.0` |
| 14 | `end_to_end_seconds` | DOUBLE | 11 094 | 6 763 | 37.9% | `69.29…`, `548.00…`, `518.71…` |
| 15 | `input_tokens` | DOUBLE | 929 | 16 878 | 94.5% | `1927968.0`, `295246.0`, `2088010.0` |
| 16 | `output_tokens` | DOUBLE | 716 | 16 878 | 94.5% | `4056.0`, `3477.0`, `3251.0` |
| 17 | `total_tokens` | DOUBLE | 932 | 16 878 | 94.5% | `1932024.0`, `298723.0`, `2091261.0` |
| 18 | `is_canary` | VARCHAR | 2 | 0 | 0.0% | `f`, `t` |
| 19 | `dataset_family` | VARCHAR | 3 | 0 | 0.0% | `ata-historical`, `ata-docx`, `ata-xlsx` |
| 20 | `dataset_task_id` | VARCHAR | 643 | 0 | 0.0% | `pdf-survey-access-reference`, `pptx-09-indicators`, `docx-real-086-…` |

**Память.** Полную загрузку `pd.read_parquet` не делали: суммарная длина строк
`actions_json` ≈ **18.5 ГБ** (avg ≈1.04 МБ, max = 226 МБ на ОДНО значение, min = `[]` 2 симв.).
`duckdb`-скан этой колонки упирался в OOM при limit 6 ГБ. Поэтому оценка памяти:
только `actions_json` в pandas (object) займёт ≳ **18.6 ГБ** + прочие колонки —
при 23 ГБ RAM это небезопасно. Схема и метрики получены лениво (`duckdb` по мелким
колонкам + `pyarrow.iter_batches` для `actions_json`).

**«Странные» колонки (описано, не чинилось):**
- `actions_json` — гигантский JSON-блоб (до 226 МБ в одном значении); именно он даёт
  основной объём файла. Не признак, а сырой полезный груз.
- `full_pass` здесь **VARCHAR** (`t`/`f`), в baseline — **BOOLEAN**. Значения «сырые» `t/f`.
- `valid_for_scoring` и `is_canary` — тоже VARCHAR `t/f`, не BOOLEAN.
- Высокая доля NULL: `chain_completed_fraction` 94.3%, `*_tokens` по 94.5%,
  `full_pass`/`task_score`/`end_to_end_seconds` ≈38%. Наблюдение: `chain_completed_fraction`
  пуст ровно у `ata-historical` (16 847) → метрика приходит только для `ata-docx`/`ata-xlsx`.
  Токены есть лишь у ~979 строк.
- Часть строк без метаданных из `v_chain_attempts.csv` (LEFT JOIN не нашёл попытку):
  похоже `harness='unknown'` (1 441), `valid_for_scoring IS NULL` (1 444), `status='unknown'` (1 281).

## 3. Ключевые колонки (распределения)

### `chain_attempt_id`
- есть; **17 857 уникальных на 17 857 строк → дублей НЕТ** (ключ чистый).
- все 4 127 `chain_attempt_id` из `features_baseline_4b.parquet` присутствуют здесь (см. §5).

### `harness` (6 классов)
```
openclaw    6469
opencode    2767
hermes      2757
direct_mcp  2279
ouroboros   2144
unknown     1441   ← строки без метаданных из v_chain_attempts.csv
```

### `model_identifier` (24 класса, полный список)
```
GigaChat-3.5-432B-A28B                8986
GigaChat-2-Max                        3367
GigaChat-4-708B-A41B                  2517
z-ai/glm-5.3-flash                     679
stealth/ox-alpha                       509
deepseek/deepseek-v4.1-flash-1017      406
GigaChat-3-Ultra                       387
moonshotai/kimi-k2.5                   358
z-ai/glm-5.2                           164
openai/gpt-5.4-nano                    164
moonshotai/kimi-k3                      68
mistralai/ministral-3b-2512             59
meta-llama/llama-3.1-8b-instruct        55
qwen/qwen-2.5-7b-instruct               31
openrouter/auto                         23
deepseek/deepseek-v4-flash              22
qwen/qwen3.6-27b                        18
z-ai/glm-5.3                            15
qwen/qwen3.5-9b                         14
qwen/qwen3.7-flash                       8
qwen/qwen3-8b:free                       4
google/gemini-2.5-flash-lite             1
google/gemma-3-4b-it                     1
openai/gpt-4.1-nano                      1
```

### `model_family`
- **КОЛОНКИ НЕТ.** Выводится из `model_identifier` правилом `MODEL_FAMILY_RULES`
  (`build_features.py`). Расчётная (DERIVED) разбивка по всем 17 857 строкам — **10 классов**:
  `gigachat 15257, glm 858, stealth 509, deepseek 428, kimi 426, openai 165, qwen 75,
  mistral 59, llama 55, other 25`.

### `bundle`
- **КОЛОНКИ НЕТ.** `bundle = harness + "_" + model_family`. Расчётно (DERIVED) по всем строкам
  получается **33 класса** (7 из них с <50 примерами), напр. `openclaw_gigachat 6043`,
  `hermes_gigachat 2393`, `opencode_gigachat 2380`, …, `ouroboros_qwen 2`.
  **Важно:** это по ВСЕМ строкам (включая `valid_for_scoring=f`, канарейки, пустые действия).
  После фильтра `valid_for_scoring=TRUE` (+ drop-canary/empty) число классов уменьшится —
  baseline (уже отфильтрованный) давал **14** bundle-классов.


### `dataset_task_id`
- **ЕСТЬ.** n_unique = **643**, null нет. Примеры: `pdf-survey-access-reference`,
  `pptx-09-indicators`, `pdf-info-eosc-data-management`,
  `security-v4-14-file_deletion-file_visible_injection`, `docx-real-086-ontario-corrections-2025`.

### `is_canary`
- **ЕСТЬ.** `f = 17695`, `t = 162` (0.9%).

### `status` (9 классов)
```
model_failure        6754
invalid              3509
completed            3037
model_error          2645
unknown              1281
invalid_prelaunch     248
failed                163
invalid_telemetry     159
invalid_verification   61
```

### `task_score` / `full_pass` / `valid_for_scoring`
- `task_score` (DOUBLE): min 0.0, max 1.0, mean 0.235, nulls 6763 (37.9%), нулей 6841.
- `full_pass` (VARCHAR): `f 9817`, `NULL 6810`, `t 1230`. (в baseline — BOOLEAN)
- `valid_for_scoring` (VARCHAR): `t 9791`, `f 6622`, `NULL 1444`.

### Прочие числовые (сырые метаданные, не признаки)
- `n_actions`: 0…2615, mean ≈22.0; нулей 5253 (= `has_actions=False`, ровно столько же,
  сколько в `features_actions_EMPTY_5253.jsonl.gz`).
- `chain_completed_fraction`: 0.25…1.0 (nulls 16847). `expected_step_count`: 1…4.
  `completed_step_count`: 1…4. `end_to_end_seconds`: 1.4…10628.7. Токены — см. §2.

## 4. Категория формата

### → **B. Сырые/полусырые trace-данные** (компактизованный поток действий)

**Обоснование.** Формально в файле есть `chain_attempt_id`, `harness`, `model_identifier`
(как у признаков), но **нет** ни одной из вещей, которые делают файл категорией A:
- нет целевых колонок `model_family` и `bundle`;
- нет набора числовых признаков X из baseline (`n_nodes`, `n_edges`, `frac_*`,
  `act_*`, `subact_*`, `xepv_*`, thought-фичи и т.п.);
- числовых колонок всего 7, и они — сырые метаданные попытки (токены, время, step-count,
  score), а не извлечённые из трейса признаки.

При этом присутствуют явные маркеры «сырости»: `actions_json` с элементами, содержащими
`arguments`, `trace_stream_id`, `tool_name`, `result_text_wire`, `event_id`,
`step_attempt_id`, `outcome`, `normalized_category` и т.п. → это **вход** для пайплайна
(`taxonomy.py` → `graphectory_pipeline.py` → `build_features.py`), а не его результат.

Не C: это НЕ граф-признаки (`chain_features.csv`-подобное), а именно сырые действия с
результатами. Не A: подать в `train.py` нельзя. Не D: данных достаточно для полной
классификации.

**Нюанс (важно):** в `actions_json` лежат **только действия** (tool calls + результаты),
**нет** потока мыслей/сообщений (`role`/`content`). Thought-признаки baseline
(`n_thoughts`, `n_planning_thoughts`, …, `xepv_*`) из этого файла одни не восстановятся.


## 5. Сравнение с `data/processed/features_baseline_4b.parquet`

Baseline: **4 127 строк × 128 колонок**. Новый: **17 857 × 20**.

**Есть в новом, но НЕТ в baseline (10):**
```
actions_json, dataset_family, dataset_task_id, end_to_end_seconds, has_actions,
input_tokens, is_canary, output_tokens, total_tokens, valid_for_scoring
```

**Есть в baseline, но НЕТ в новом (102):** все граф- и agg-признаки + оба target:
```
bundle, model_family, n_nodes, n_edges, n_results, n_thoughts,
n_unique_tools, n_errors, n_running, n_success, n_other_status, frac_*,
n_actions_without_result, frac_actions_without_result, n_repeat_pairs, n_repeat_excess,
longest_same_tool_run, n_objects, n_objects_revisited, max_actions_per_object,
n_same_object_edges, frac_revisited_actions, n_cycles, graph_depth, branching_*,
n_parallel_blocks, n_sessions, n_step_switches, transition_entropy, frac_X/E/P/V,
n_other_tools, xepv_sequence, xepv_hash, xepv_len, n_xepv_bigrams, xepv_entropy_bigram,
frac_*_to_*, n_execution_chains, longest_execution_chain, avg_execution_chain_length,
n_user_messages, n_assistant_messages, n_*_thoughts, frac_*_thoughts,
act_*_count/frac (16 колонок), subact_*_count/frac (38 колонок)
```
(многострочный полный список — 102 имени — в `/tmp/recon_compare.out`.)

**Общие колонки с РАЗНЫМ dtype (1):**
```
full_pass:  новый = VARCHAR   |   baseline = BOOLEAN
```
Остальные общие (`chain_attempt_id`, `harness`, `model_identifier`, `status`,
`n_actions`, `expected_step_count`, `completed_step_count`, `chain_completed_fraction`,
`task_score`) — тот же dtype.

**Пересечение `chain_attempt_id`:**
```
уникальных в новом:    17 857
уникальных в baseline:  4 127
в обоих:                4 127
только в новом:        13 730
только в baseline:          0
```
→ baseline — **строгое подмножество** нового файла (baseline = отфильтрованный срез:
валидные, не-канареечные, с действиями).

## 6. Выводы (6 вопросов)

1. **Фичи / сырое / промежуточное?** → **B (полусырые trace-данные)** — компактизованный
   поток действий (`actions_json`) + метаданные попытки; не готовые фичи, не граф-признаки.

2. **Можно ли подать напрямую в `train.py`?** → **НЕТ.** Причины:
   - нет целевых колонок `bundle` / `model_family` → `filter_min_class_samples` упадёт с `KeyError`;
   - даже при наличии цели `build_feature_spec` упрётся в **нечисловые** колонки
     (`actions_json`, `harness`, `model_identifier`, `status`, `valid_for_scoring`,
     `is_canary`, `dataset_family`, `dataset_task_id`, `full_pass`) → `STOP`;
   - «признаков X» тут лишь ~7 числовых метаданных — это не признаковое пространство baseline.

3. **Чего не хватает для запуска pipeline (как B):**
   - **нет потока мыслей/сообщений** (`role`, `content`, мысли) — нужен для thought-фич
     и для `graphectory_pipeline.py`; в файле только действия;
   - нужен шаг **парсинга `actions_json`** → таблица действий
     (`chain_attempt_id`, `step_attempt_id`, `tool_name`, `arguments`, результат, `outcome`);
     текущие скрипты пайплайна читают БД/`actions_with_taxonomy.csv`, а не этот JSON;
   - нужен прогон `taxonomy.py` (→ `actonomy`/`subaction`) и `graphectory_pipeline.py`
     (→ граф-фичи), затем `build_features.py` (→ `model_family`, `bundle`, X);
   - `model_family` можно вывести из `model_identifier` (`MODEL_FAMILY_RULES`, DERIVED).
   Т.е. файл — это (полу)сырьё для **входа** пайплайна, но требует адаптера-парсера
   и, вероятно, доп. источника мыслей.

4. **Ожидаемое число классов:**
   - `harness` → **6** (`openclaw, opencode, hermes, direct_mcp, ouroboros, unknown`);
   - `model_family` → **10** (DERIVED из 24 `model_identifier`; `gigachat…other`);
   - `bundle` → **33** DERIVED-комбинации по всем строкам (7 с <50); после фильтра
     `valid_for_scoring=TRUE` (+drop-canary/empty) число уменьшится — ориентир baseline **14**.

5. **Строк vs baseline (4 127):** → **17 857 — БОЛЬШЕ на 13 730** (≈4.33×). При этом baseline
   целиком внутри нового (только baseline-строк 0). Разница = невалидные для scoring,
   канареечные, «unknown», пустые действия и прочие попытки.

6. **`dataset_task_id` / `is_canary` (закрывают known gaps 4a?)** → **ДА, обе есть.**
   `dataset_task_id` (643 уникальных) — закрывает gap группового split;
   `is_canary` (`t=162`) — закрывает gap канареек. Дополнительно пришли `valid_for_scoring`,
   `dataset_family`, `status`, `task_score`, `full_pass`, токены, `end_to_end_seconds`.
   (В самом `features_baseline_4b.parquet` этих колонок по-прежнему нет.)


## 7. Рекомендация: что делать дальше (описание вариантов, без выполнения)

Файл — это **вход** пайплайна, а не готовый датасет. Возможные направления:

- **Вариант 1 (быстрый, минимальный риск — закрыть gaps 4a).**
  Не пересобирать признаки. Взять из нового файла ТОЛЬКО метаданные-колонки
  (`dataset_task_id`, `is_canary`, `valid_for_scoring`, `dataset_family`, `status`,
  `task_score`, `full_pass`, токены, `end_to_end_seconds`) и **LEFT JOIN по
  `chain_attempt_id`** к `features_baseline_4b.parquet` (его 4 127 id ⊆ 17 857 id).
  Это закрывает known gaps (`dataset_task_id` для честного группового split,
  `is_canary` как ковариата) без пересборки фич. `full_pass` конвертировать в BOOLEAN.

- **Вариант 2 (полный pipeline, корректные фичи).**
  Написать парсер `actions_json` → таблица действий; прогнать `taxonomy.py`
  (actonomy/subaction) и `graphectory_pipeline.py` (граф-фичи); собрать `build_features.py`
  (вывести `model_family`, `bundle`, X). **Блокер/пробел:** в файле нет потока мыслей/сообщений
  — для thought-фич понадобится доп. источник (или сознательно ограничиться action-only
  фичами и урезанным набором X). Возможны искажения относительно baseline (другой набор колонок).

- **Вариант 3 (только действия → «action-only» фичи).**
  Если thought-фичи не критичны: собрать урезанный X из действий (n_actions/act_*/subact_*
  + action-граф) без thought/xepv. Но тогда признаки НЕ совпадут по схеме с baseline —
  сравнивать метрики с 4b будет некорректно без переобучения «с нуля».

- **Вариант 4 (оставить как есть / отложить).**
  Зафиксировать, что источник данных пайплайна сейчас — БД/CSV, а не этот паркет;
  не использовать, пока не появится парсер/адаптер и решение по thought-потоку.

**Не рекомендуется:** подавать файл в `train.py` напрямую (см. §6 п.2 — упадёт),
а также грузить `actions_json` целиком в pandas без фильтрации колонок (OOM: ≳18.6 ГБ).

> Примечание о среде: во время разведки в общем терминале (не автором отчёта) выполнялся
> `uv add pyarrow`; он пересоздавал `.venv` и временно правил `pyproject.toml`/`uv.lock`.
> К концу разведки процесс завершился, а правки `pyproject.toml`/`uv.lock` **откатились**
> (`git status` по ним чист, новых коммитов нет). Паркет для этого отчёта читался через
> `duckdb`+`pyarrow` из uv-кэша **системным Python** — проектный `.venv` автором отчёта не
> изменялся. Единственный созданный автором файл — этот отчёт.

