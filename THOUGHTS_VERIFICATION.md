# THOUGHTS_VERIFICATION — проверка `data_postgres/features_thoughts.parquet` перед фазой 5b

**Дата проверки:** 2026-12-09
**Файл:** `data_postgres/features_thoughts.parquet`
**Цель:** убедиться, что выгрузка мыслей полная, корректная и пригодная для
`graphectory_pipeline.py --thoughts-from` **до** полного прогона 5b.

> **Режим проверки**: только чтение parquet. Pipeline/taxonomy/build_features НЕ запускались,
> модели не обучались, в БД не ходили, `.env` не читали, исходный `features_thoughts.parquet`
> не перезаписывался. Все классификации получены **реальными** функциями из `src/agent_traces/taxonomy.py`
> (`_extract_text`, `_strip_service_text`, `is_meaningful_text`, `classify_thought`), а `_thought_type_of`
> воспроизведён 1:1 по логике `graphectory_pipeline.py:316-338` (`_strip_service_text(_extract_text(...))`
> → `is_meaningful_text` → `classify_thought`).
>
> **Окружение**: `/run/host/usr/bin/python3.12` + `PYTHONPATH=.venv/lib/python3.12/site-packages`
> (pyarrow 26.0.1, pandas 3.1.2, numpy 2.5.5 — как указано в `PARQUET_PIPELINE.md`). Для импорта
> `taxonomy` подставлены лёгкие заглушки отсутствующих `dotenv`/`sqlalchemy` (чистые функции
> таксономии их не используют). Скрипт проверки — `/tmp/verify_thoughts.py` (вне репозитория).

---

## Итоговый вердикт (кратко)

| Вопрос | Ответ |
|---|---|
| Файл готов для 5b? | **Технически да** (схема/типы/целостность безупречны), **но выборка мыслей системно смещена по харнесам** — см. Шаг 4 |
| Option A (только 8 345 чистых) или Option B (все 17 857)? | **Option A** — разброс покрытия по харнесам **93.1 п.п.** (≫ 25), системный пропуск |
| Что блокирует полный прогон? | Ничего «падающего»: 0 orphan, 0 дублей, 0 null-ключей. **Ограничение — не сам файл, а смещение**: мысли покрывают лишь 46.7% цепочек, при этом `ouroboros` 93% vs `unknown` 0%. |

**Ключевые предупреждения (WARNING):**
- **(БЛОКИРУЮЩЕЕ, Шаг 4)** Покрытие мыслями по харнесам крайне неоднородно: `ouroboros` 93.1%,
  `opencode` 67.9%, `hermes` 76.8%, `direct_mcp` 34.7%, `openclaw` 24.1%, `unknown` 0.0%.
  Разброс **93.1 п.п.** → признаки `n_*_thoughts` будут означать разное для разных харнесов
  (selection bias). Рекомендуется Option A (только 8 345 цепочек с мыслями) либо пересборка
  мыслей с расширенным фильтром.
- **(INFO, Шаг 7)** Прогнозные baseline-числа (сумма ≈ 11 500–12 500) не совпали: фактическая
  сумма **27 812** (после штатного дедупа `dedup_thoughts` — **27 790**). Похоже, baseline считался
  на более узком подмножестве цепочек (ср. `chain_features.csv` = 4 127 строк). Это не блокер.
- Все «ожидаемые» проверки (Шаги 1–3, 5, 6) — **PASS**: схема совпала, orphan = 0, дубли = 0,
  `n_meaningful` = 27 341 (в диапазоне 27 000–28 000), `n_empty` = 138 (< 1 000), smoke 12/2/0 совпал.

---

## Шаг 1 — файл и схема

```
path   : data_postgres/features_thoughts.parquet
size   : 6281475 bytes (5.99 MiB)
mtime  : 2026-12-09T02:39:58
shape  : 27812 rows x 6 cols
```

Колонки и dtypes (pyarrow):

| # | column | arrow dtype | pandas dtype |
|---|---|---|---|
| 1 | `chain_attempt_id` | `string` | `str` (object) |
| 2 | `step_attempt_id` | `string` | `str` (object) |
| 3 | `trace_stream_id` | `string` | `str` (object) |
| 4 | `event_order` | `int64` | `int64` |
| 5 | `content` | `string` | `str` (object) |
| 6 | `tool_call_id` | `string` | `str` (object) |

- Memory usage: `pyarrow` nbytes = **19 312 945 B** (~18.4 MiB); pandas deep memory = **19 865 837 B** (~18.9 MiB).
- **Совпадение с ожидаемой схемой (`chain_attempt_id, step_attempt_id, trace_stream_id, event_order, content, tool_call_id`): ДА.**
  Число колонок = 6 (не больше/не меньше), порядок совпадает → **WARNING по схеме отсутствует**.

---

## Шаг 2 — полнота (completeness)

### 2.1. `chain_attempt_id`

- `n_unique` = **8 345**
- строк с дублирующимся `chain_attempt_id`: **4 216** (одна мысль = одна строка → дубли ожидаемы)
- max строк на одну цепочку: **112** (цепочка `8b5ea83f-8fcc-5e8f-b28f-a5ca7672e1bf`)
- `n_unique <= n_rows`: **True**
- сравнение с `features_compact_all.parquet`:
  - всего строк в compact_all: **17 857**, `n_unique chain_attempt_id` = **17 857** (1:1)
  - **orphan** (chain_attempt_id, который есть в thoughts, но НЕТ в compact_all): **0** ✅
  - **chain_attempt_id из compact_all без единой мысли**: **9 512** (ожидание ~9 512 ✅)

### 2.2. Сравнение с прошлым прогоном

| метрика | было | сейчас | дельта |
|---|---|---|---|
| строк | 27 812 | **27 812** | **+0** |
| уникальных `chain_attempt_id` | 8 345 | **8 345** | **+0** |

→ Файл **идентичен** прошлому прогону (INFO, дельт нет; это та же сборка, не пересобранная).

### 2.3. `step_attempt_id`

- `n_null` = **0** ✅
- `n_unique` = **17 972**
- уникальных пар `(chain_attempt_id, step_attempt_id)` = **17 972** (== `n_unique`,
  т.е. один `step_attempt_id` принадлежит ровно одной цепочке; одна пара = один шаг цепочки ✅)

### 2.4. `trace_stream_id`

- `n_null` = **0**
- `n_unique` = **17 972** (1:1 с шагами)
- **`stream_kind` отсутствует в этой выгрузке** → `value_counts` по `stream_kind` невозможен.
  (Это ожидаемо: `download_thoughts.py` фильтрует `event_type='output' AND stream_kind='tool_trace'`
  и пишет только `trace_stream_id`; `load_thoughts_df` проставит `stream_kind='tool_trace'` по умолчанию.)

### 2.5. `event_order`

- dtype = **int64**, `n_null` = **0** ✅
- проверка монотонности на 5 случайных парах `(chain_attempt_id, step_attempt_id)`:

| пара (chain/step) | n | монотонно неубывающая | orders |
|---|---|---|---|
| 347a4456 / d299aeef | 1 | True | [10] |
| 0cb51111 / 03395752 | 1 | True | [10] |
| 81e52774 / 2b8ad6c0 | 1 | True | [0] |
| 7567c82d / 12acec07 | 1 | True | [40] |
| 6a7e876b / 7098ff11 | 1 | True | [4] |

- все 5 неубывающие: **True** ✅ (в выборке у каждой пары ровно 1 событие — по выгрузке
  мыслей на шаг приходится, как правило, одна реплика ассистента; см. 2.3/6.2)

---

## Шаг 3 — `content`: типы и размеры

### 3.1. dtype
`content` — **строка** и в parquet (`string`), и в pandas (`str`) → это именно `content #>> '{}'`
(JSON-проекция), а не отдельные методы jsonb. Разбор на блоки делает `taxonomy._extract_text`.

### 3.2. Примеры (10 строк с разными `chain_attempt_id`, первые 200 симв.)
| chain (8) | content (обрезано) |
|---|---|
| `0000f8c8` | `"I'll start by inspecting the workspace and the delivered PDF.\n\n"` |
| `0006a571` | `"Maximum steps reached. Here's the status.\n\n## Completed\n- Inspected `source.pptx`: 37 slides, 9144000×5143500 EMU, two masters, blank layout available.\n- Extracted the four requested excerpts and thei"` |
| `000b9c0f` | `'NO_REPLY'` |
| `000ba599` | `'Я не могу работать с файлами PowerPoint (.pptx), так как у меня нет инструментов для чтения, редактирования или создания таких файлов.'` |
| `001c8f78` | `'I cannot process Excel files with the available tools.'` |
| `002a7b69` | `'I cannot help currently because the available tools do not support reading or editing PowerPoint (.pptx) files.'` |
| `003046e7` | `'I have repeatedly attempted to read the source.xlsx file but have been unable to progress beyond the first 500 lines due to a system limitation on tool calls...'` |
| `003f3a4d` | `'The appendix slides have been added to the presentation. Slide 39 is titled "Supporting evidence 1" and contains a table...'` |
| `003f4438` | `'The structure is correct now. Since writing 266 rows individually via the tool would be very tedious, let me use a Python script via the filesystem to build the file programmatically. First, let me ch...'` |
| `005e4b3d` | `'I cannot read PDF files at the moment, so I cannot extract the required text from source.pdf.'` |

→ Реальные тексты ассистента (планирование/завершение/отказы модели) — дефолт `role='assistant'` корректен.

### 3.3. Размеры `content` (в байтах, utf-8)
| n_null | min | median | mean | p95 | p99 | max | строк > 1 MiB |
|---|---|---|---|---|---|---|---|
| **0** | **3** | **266** | **558.2** | **1 819** | **3 322** | **17 480** | **0** |

→ Гигантских «мыслей» нет, максимум ~17 КБ. Подозрительных (>1 МБ) — 0.

### 3.4. Тип после `json.loads`
| python-тип | n | пример |
|---|---|---|
| `str` | **27 627** | `"I'll start by inspecting the workspace..."` |
| `dict` | **136** | `'{\n  "delivery_control": "keep"\n}'` |
| `str(unparsable)` | **49** | `'[assistant turn failed before producing content]'` |

- `dict` (136) — это JSON-объекты без текстового блока; `_extract_text` вернёт `""` → Empty.
- `str(unparsable)` (49) — начинаются с `[`, но это не валидный JSON (`"[assistant turn failed...]"`),
  `_extract_text` вернёт их как текст (идут в классификацию, напр. `failed` → Reflecting).

### 3.5. Служебные токены (точные счётчики по сырому `content`, это нормально — уйдут в Empty)
| маркер | count |
|---|---|
| `content == 'NO_REPLY'` | **298** |
| содержит `<unk>` | **35** |
| содержит `<\|...\|>` | **3 158** |

> Внимание: `<|...|>` встречается в 3 158 строках, но «служебными целиком» (→ Empty) являются лишь
> те, где кроме токена нет обычного текста (см. 3.6, `n_service` = 325).

### 3.6. Применение `taxonomy._extract_text` ко всем строкам (chunked по 1000)
| категория | n |
|---|---|
| `n_empty` (после `_extract_text`, пусто/whitespace) | **138** |
| `n_service` (только NO_REPLY / MEDIA:* / `<unk>` / `<\|...\|>`) | **325** |
| `n_meaningful` (через `is_meaningful_text`) | **27 341** |
| `n_short` (≤5 симв., не служебный) | **8** |
| **сумма** | **27 812** (= числу строк ✅) |

- `n_meaningful` = **27 341** — в ожидаемом диапазоне 27 000–28 000 ✅
- `n_empty` = **138** < 1 000 ✅

---

## Шаг 4 — `has_thoughts` по harness (БЛОКИРУЮЩАЯ ПРОВЕРКА)

Источник `harness`/`model_identifier` — `features_compact_all.parquet`. LEFT JOIN по
`chain_attempt_id`, флаг `has_thoughts = chain_attempt_id in thoughts`.

| harness | total | with_thoughts | % | без thoughts |
|---|---|---|---|---|
| openclaw | 6 469 | 1 562 | 24.1% | 4 907 |
| opencode | 2 767 | 1 880 | 67.9% | 887 |
| hermes | 2 757 | 2 117 | 76.8% | 640 |
| direct_mcp | 2 279 | 790 | 34.7% | 1 489 |
| ouroboros | 2 144 | 1 996 | 93.1% | 148 |
| unknown | 1 441 | 0 | 0.0% | 1 441 |
| **ИТОГО** | **17 857** | **8 345** | **46.7%** | **9 512** |

- **max% = 93.1** (harness `ouroboros`)
- **min% = 0.0** (harness `unknown`)
- **разброс = max% − min% = 93.1 п.п.**
- даже без `unknown`: 93.1 − 24.1 = **69.0 п.п.** (тоже ≫ 25)

**ВЕРДИКТ: разброс > 25 п.п. → системный пропуск → только 8 345 чистых (Option A).**

Проверка `model_identifier` для крайних харнесов:

`unknown` (0% — thoughts нет ни у одной модели):
```
moonshotai/kimi-k2.5                358
GigaChat-3-Ultra                    356
GigaChat-2-Max                      300
openai/gpt-5.4-nano                 164
GigaChat-3.5-432B-A28B               92
mistralai/ministral-3b-2512          59
meta-llama/llama-3.1-8b-instruct     55
qwen/qwen-2.5-7b-instruct            31
openrouter/auto                      23
openai/gpt-4.1-nano                   1
(моделей С thoughts: 0)
```

`ouroboros` (93.1% — покрытие высокое, но и там есть «дыры»):
```
БЕЗ thoughts:                         С thoughts:
GigaChat-3.5-432B-A28B      106       GigaChat-3.5-432B-A28B    1199
z-ai/glm-5.3-flash           37       GigaChat-4-708B-A41B       502
deepseek/deepseek-v4.1-flash  2       stealth/ox-alpha           100
z-ai/glm-5.2                  2       z-ai/glm-5.3-flash          88
qwen/qwen3.7-flash            1       deepseek/deepseek-v4.1-flash 76
```

**Интерпретация:** пропуск мыслей коррелирует и с харнесом, и с семейством модели —
это **не случайные пропуски**, а системная недоступность `event_type='output' AND stream_kind='tool_trace'`
для части харнесов/моделей (см. фильтр в `download_thoughts.py:30-32`). Отдельно: `unknown`
(harness = NULL, 1 441 цепочка) — 0% покрытия, т.е. целый срез без мыслей.

> Вывод: брать «все 17 857» (Option B, NaN для без-thoughts) **нельзя без оговорок** — тогда
> `n_*_thoughts` будут систематически занижены для `openclaw`/`direct_mcp`/`unknown` и завышены для
> `ouroboros`; это утечка метки harness в признаки. Рекомендуется **Option A** (8 345 цепочек с мыслями).

---

## Шаг 5 — сверка со smoke (3 цепочки)

| chain (префикс) | harness | строк сейчас | типы после `classify_thought` | n_thoughts в smoke | совпало |
|---|---|---|---|---|---|
| `0000f8c8...` | direct_mcp | **12** | `{Planning: 12}` | 12 | **ДА ✅** |
| `0006a571...` | opencode | **2** | `{Planning: 1, Completion: 1}` | 2 | **ДА ✅** |
| `000a0190...` | openclaw | **0** | `{}` (цепочки нет в выгрузке) | 0 | **ДА ✅** |

→ Все 3 совпали, типы тоже (`direct_mcp` = 12×Planning; `opencode` = Planning+Completion).
**Файл не пересобран/не изменился** относительно smoke (согласуется с 2.2: дельт нет).

---

## Шаг 6 — целостность данных

### 6.1. `event_order`
- `n_null` = **0** ✅
- `n_negative` = **0** ✅

### 6.2. Дубли ключа `(chain_attempt_id, step_attempt_id, event_order, stream_kind)`
`stream_kind` в выгрузке отсутствует → в качестве идентификатора потока использован `trace_stream_id`.

- групп с >1 строкой по ключу `(chain, step, event_order, trace_stream_id)`: **0** ✅
  (вовлечённых строк: 0)
- групп `(chain, step, event_order)` с >1 строкой и **идентичным** `content`: **0** ✅
- строк, совпадающих по `(chain, step, event_order, content)` (что схлопнул бы дедуп): **0** ✅

→ Дублей, которые бы «схлопнул» дедуп (`dedup_thoughts`), практически нет: полный `dedup_thoughts`
по ключу `(chain, step, md5(content))` убирает всего **22 строки** (27 812 → **27 790**), т.е. 0.08%.
Это ожидаемо (разные потоки в этой выгрузке не представлены — все `tool_trace`), риска потери
различных мыслей нет.

### 6.3. Содержимое для orphan `chain_attempt_id`
- orphan-цепочек нет (**0**) → **битых ссылок нет**, все мысли ссылаются на существующие цепочки ✅
- (Если бы были — вывели бы count и 5 примеров; здесь выводить нечего.)

---

## Шаг 7 — распределение мыслей по типам (прогноз)

Применён `_thought_type_of` (== `classify_thought(_strip_service_text(_extract_text(...)))` с порогом
`is_meaningful_text`) ко всем строкам (chunked по 1000):

| тип | n | % |
|---|---|---|
| Planning | **11 377** | 40.9% |
| Reasoning | **1 886** | 6.8% |
| Verification | **4 124** | 14.8% |
| Completion | **4 838** | 17.4% |
| Reflecting | **1 956** | 7.0% |
| Other | **3 160** | 11.4% |
| Empty | **471** | 1.7% |
| **сумма** | **27 812** | 100% |

- **Empty = 1.7%** (471 ≤ 10% — порог `is_meaningful_text` применился корректно, предупреждение НЕ сработало ✅)
- сумма всех `n_*_thoughts` (без Empty) = **27 341** (= `n_meaningful` ✅); после штатного дедупа — **27 319**.

**Сверка с прогнозом (baseline-числа `Empty ≈ 0, Other ≈ 1 737–2 500, Reasoning ≈ 813–1 300, сумма ≈ 11 500–12 500`):**
- `Empty ≈ 0` — согласуется (факт 1.7%, 471) ✅
- `Other` 3 160 и `Reasoning` 1 886, сумма **27 812** — **выше** baseline-диапазонов (≈ 2.2–2.4×).
- Причина (INFO, не блокер): baseline, судя по всему, считался на **более узком подмножестве цепочек**
  (ср. `chain_features.csv` = 4 127 строк vs наши 8 345 цепочек с мыслями). Пропорции (Reasoning ≈ 6.8%,
  Other ≈ 11.4%) качественно близки к прогнозу; в абсолюте ожидаемая сумма не выполняется из-за
  ~вдвое большего объёма цепочек с мыслями в текущей сборке.

---

## Ответ (по требуемому формату)

1. **Файл:** `data_postgres/features_thoughts.parquet`; размер **6 281 475 B (5.99 MiB)**;
   mtime **2026-12-09T02:39:58**; shape **27 812 × 6**.

2. **Схема:** `chain_attempt_id, step_attempt_id, trace_stream_id, event_order(int64), content, tool_call_id`.
   Совпадение с ожиданием — **ДА** (6 колонок, порядок совпадает, WARNING нет).

3. **Полнота:** **27 812** строк / **8 345** уникальных `chain_attempt_id` / **9 512** цепочек
   без thoughts (ожидание ~9 512 ✅) / **orphan = 0**. Дельт к прошлому прогону нет (+0/+0).

4. **`content`:** dtype = `string`; `n_null` = 0; размеры (байты) min/median/mean/p95/p99/max =
   **3 / 266 / 558.2 / 1 819 / 3 322 / 17 480**, строк > 1 МБ — **0**. После `_extract_text`:
   `n_meaningful` = **27 341**, `n_empty` = **138**, `n_service` = **325** (плюс `n_short` = 8).
   Типы после `json.loads`: `str` 27 627, `dict` 136, `str(unparsable)` 49.

5. **Таблица `has_thoughts` по harness** — см. Шаг 4. Разброс **93.1 п.п.** (без `unknown` — 69.0 п.п.)
   → **пропуски системны**, не случайны → **Option A** (только 8 345 цепочек с мыслями).

6. **Smoke-сверка:** 3 цепочки совпали — `0000f8c8` (direct_mcp) 12, `0006a571` (opencode) 2,
   `000a0190` (openclaw) 0 ✅. Файл не пересобран.

7. **Целостность:** `event_order` null = **0**, negative = **0**; дублей ключа
   `(chain, step, event_order, trace_stream_id)` = **0** (и по content тоже 0); orphan = **0**
   (битых ссылок нет). `dedup_thoughts` схлопывает лишь 22 строки (0.08%).

8. **Распределение мыслей:** Planning 11 377, Reasoning 1 886, Verification 4 124, Completion 4 838,
   Reflecting 1 956, Other 3 160, **Empty 471 (1.7%)**; сумма **27 812** (без Empty — 27 341).
   Empty ≪ 10% → порог `is_meaningful_text` применился корректно.

9. **Главный вывод:**
   - **Файл готов для 5b технически: ДА** — схема совпадает, типы корректны, null-ключей нет,
     orphan = 0, дублей нет, `content` парсится, `n_meaningful` = 27 341 (в диапазоне), smoke совпал.
     Исправлять в самом файле нечего.
   - **Option A или B:** рекомендуем **Option A** (только **8 345** «чистых» цепочек с мыслями).
     Причина — системное смещение покрытия по харнесам (разброс 93.1 п.п.), из-за которого
     `n_*_thoughts` для Option B (все 17 857) кодировали бы harness, а не поведение.
   - **Что блокирует полный прогон:** именно **неоднородность покрытия мыслей** (Шаг 4),
     а не дефекты parquet. Варианты действий:
     1. запустить 5b на **Option A** (8 345 цепочек с мыслями) — безопасно;
     2. либо **не использовать** `n_*_thoughts`/`frac_*_thoughts` как признаки на Option B
        (или вводить флаг `has_thoughts`), если нужны все 17 857;
     3. в перспективе — **пересобрать** `features_thoughts.parquet` с более широким фильтром
        (напр. убрать жёсткую привязку к `stream_kind='tool_trace'` / `event_type='output'`),
        чтобы выровнять покрытие по `openclaw`/`direct_mcp`/`unknown`.

---

### Приложение — как воспроизвести

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces
PYTHONPATH=.venv/lib/python3.12/site-packages \
  /run/host/usr/bin/python3.12 /tmp/verify_thoughts.py
```

Скрипт `/tmp/verify_thoughts.py`: read-only, не пишет в parquet, не ходит в БД, использует реальные
функции `taxonomy.py` (заглушки только для `dotenv`/`sqlalchemy`, которые таксономии на пути мыслей не нужны).
Скрипт проверки и его вывод лежат вне репозитория (`/tmp/verify_out.txt`) — репозиторий не затронут,
кроме этого отчёта `THOUGHTS_VERIFICATION.md`.





