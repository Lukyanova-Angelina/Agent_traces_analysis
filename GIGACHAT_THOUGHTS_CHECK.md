# GIGACHAT_THOUGHTS_CHECK — «GigaChat не производит мысли»: поведение или артефакт?

**Дата:** 2026-12-09 · **Режим:** только чтение parquet. Pipeline не запускался,
мысли не пересобирались, БД не использовалась, `.env` не читался, ничего не коммитилось.

**Источники (read-only):**
- `data_postgres/features_compact_all.parquet` — 17 857 × 20 (`chain_attempt_id`, `model_identifier`, `harness`, `n_actions`, `actions_json`)
- `data_postgres/features_thoughts.parquet` — 27 812 × 6, уникальных `chain_attempt_id` = **8 345**
- `data/processed/features_baseline_4b.parquet` — 4 127 × 128

**Окружение:** `PYTHONPATH=.venv/lib/python3.12/site-packages` + `/run/host/usr/bin/python3.12`
(pandas 3.1.2, pyarrow 26.0.1, numpy 2.5.5). Скрипты — в `/tmp` (`analysis_ab.py`, `supp.py`,
`step3.py`, `step4.py`); таксономия — **реальные** функции `taxonomy.py` (`_extract_text`,
`_strip_service_text`, `is_meaningful_text`, `classify_thought`), `_thought_type_of`
воспроизведён 1:1 по `graphectory_pipeline.py:316-338`.

---

## Вердикт (кратко)

> **Премиса неверна.** GigaChat **производит мысли**. В новой выгрузке у GigaChat
> `has_thoughts = 45.2%` (не 0%), у `GigaChat-3.5-432B-A28B` — **55.7%**,
> у `GigaChat-4-708B-A41B` — **73.6%**. Пропуски мыслей **не привязаны к GigaChat**,
> а системно зависят от **харнеса** (разброс покрытия 93.1 п.п.: `ouroboros` 93.1% vs
> `unknown` 0%). Это **артефакт захвата/фильтра**, а не свойство модели.
> «9 512 цепочек без мыслей» — это **глобальная** цифра по всем моделям, а не про GigaChat.

---

## Шаг 1 — `has_thoughts` × `model_identifier` (полная таблица, 24 строки)

| model_identifier | total | with_thoughts | % |
|---|---|---|---|
| GigaChat-3.5-432B-A28B | 8986 | 5005 | **55.7** |
| GigaChat-2-Max | 3367 | 16 | **0.5** |
| GigaChat-4-708B-A41B | 2517 | 1852 | **73.6** |
| z-ai/glm-5.3-flash | 679 | 509 | 75.0 |
| stealth/ox-alpha | 509 | 439 | 86.2 |
| deepseek/deepseek-v4.1-flash-1017 | 406 | 326 | 80.3 |
| GigaChat-3-Ultra | 387 | 24 | **6.2** |
| moonshotai/kimi-k2.5 | 358 | 0 | 0.0 |
| z-ai/glm-5.2 | 164 | 137 | 83.5 |
| openai/gpt-5.4-nano | 164 | 0 | 0.0 |
| moonshotai/kimi-k3 | 68 | 15 | 22.1 |
| mistralai/ministral-3b-2512 | 59 | 0 | 0.0 |
| meta-llama/llama-3.1-8b-instruct | 55 | 0 | 0.0 |
| qwen/qwen-2.5-7b-instruct | 31 | 0 | 0.0 |
| openrouter/auto | 23 | 0 | 0.0 |
| deepseek/deepseek-v4-flash | 22 | 0 | 0.0 |
| qwen/qwen3.6-27b | 18 | 0 | 0.0 |
| z-ai/glm-5.3 | 15 | 15 | 100.0 |
| qwen/qwen3.5-9b | 14 | 0 | 0.0 |
| qwen/qwen3.7-flash | 8 | 7 | 87.5 |
| qwen/qwen3-8b:free | 4 | 0 | 0.0 |
| google/gemini-2.5-flash-lite | 1 | 0 | 0.0 |
| google/gemma-3-4b-it | 1 | 0 | 0.0 |
| openai/gpt-4.1-nano | 1 | 0 | 0.0 |
| **ИТОГО** | **17 857** | **8 345** | **46.7** |

**Ответ на ключевой вопрос:** у GigaChat `% ≠ 0`. GigaChat-3.5-432B-A28B = 55.7%,
GigaChat-4-708B-A41B = 73.6% — это **выше** среднего. Только два варианта GigaChat
почти без мыслей: `GigaChat-2-Max` (0.5%) и `GigaChat-3-Ultra` (6.2%) — причина в
харнесах (Шаг 5), а не в модели.

Агрегат по семейству GigaChat: **6 897 / 15 257 = 45.2%** — практически равно глобальным 46.7%.

---

## Шаг 2 — сравнение с baseline_4b

> Нюанс: в baseline-файле колонка `n_thoughts` **всё нули** (0 из 4 127 > 0) — она не
> заполнена. Поэтому считал сумму по типам. Реальная колонка называется
> `n_reflexive_thoughts` (не `n_reflecting_thoughts`); `n_reflecting_thoughts` в файле нет.

`sum_thoughts = n_planning + n_reasoning + n_completion + n_verification + n_other + n_reflexive`.

| model_identifier | total | sum>0 | sum==0 | mean |
|---|---|---|---|---|
| GigaChat-3.5-432B-A28B | 3086 | 1536 | 1550 | 1.63 |
| stealth/ox-alpha | 432 | 298 | 134 | 5.45 |
| z-ai/glm-5.3-flash | 222 | 123 | 99 | 12.59 |
| GigaChat-2-Max | 138 | 77 | 61 | 0.97 |
| z-ai/glm-5.2 | 133 | 90 | 43 | 4.53 |
| moonshotai/kimi-k3 | 33 | 33 | 0 | 7.06 |
| GigaChat-3-Ultra | 25 | 24 | 1 | 3.84 |
| deepseek/deepseek-v4-flash | 15 | 14 | 1 | 5.27 |
| z-ai/glm-5.3 | 15 | 15 | 0 | 8.87 |
| qwen/qwen3.5-9b | 12 | 2 | 10 | 0.17 |
| qwen/qwen3.6-27b | 9 | 6 | 3 | 4.89 |
| qwen/qwen3.7-flash | 7 | 6 | 1 | 9.14 |
| **ВСЕГО** | **4127** | **2224 (53.9%)** | **1903** | **2.80** |

**Отдельно GigaChat-цепочки в baseline:** **были мысли.**
- GigaChat-* всего: 3 249 строк, с `sum_thoughts > 0` — **1 637 (50.4%)**, среднее = **1.62**.
- `GigaChat-3.5-432B-A28B` 1 536/3 086 (49.8%); `GigaChat-2-Max` 77/138 (55.8%);
  `GigaChat-3-Ultra` 24/25 (96.0%).

**Ключевой вопрос:** в baseline у GigaChat мысли **были** (~50%). И в новой выгрузке у того же
`GigaChat-3.5-432B-A28B` покрытие даже **выше** (55.7%) → «было ↔ стало 0» **не подтверждается**.

---

## Шаг 3 — GigaChat-цепочки БЕЗ thoughts в новой выгрузке (5 примеров)

Взято 5 `chain_attempt_id` с `model_identifier=GigaChat` и `has_thoughts=False`
(все из одного parquet-row-group; читался **1 row-group**, распечатаны только 5 целевых строк):

| chain (8 префикс) | model | n_actions | tool_name (counts) |
|---|---|---|---|
| `e59fb029` | GigaChat-3.5-432B-A28B | 0 | — (`actions_json="[]"`, пусто) |
| `e5a6f48c` | GigaChat-2-Max | 1 | `read` ×1 |
| `e5a9a9d2` | GigaChat-3.5-432B-A28B | 0 | — (`actions_json="[]"`, пусто) |
| `e5b82820` | GigaChat-3.5-432B-A28B | 20 | `read` ×4, `bash` ×16 |
| `e5b8f890` | GigaChat-2-Max | 2 | `read_file` ×2 |

**Что внутри:** `actions_json` — это **только tool calls + результаты**. Текстовой реплики
там нет и быть не может: `tool_name` — исключительно инструменты (`read`/`read_file`/`bash`),
`text_response` **не встречается ни разу**, `arguments` содержат лишь аргументы инструментов
(напр. `{"path":"source.xlsx"}`). Пример сырого вида (фрагмент):
`[{"seq":1,"order":5,"tool_name":"read","arguments":{"path":"source.xlsx"},...}]`.

Вывод: из `actions_json` **нельзя** определить, писал ли GigaChat текст — этот файл по
устройству не содержит потока мыслей (`role`/`content`). Два из пяти примеров (n_actions=0)
вообще не имеют действий.

---

## Шаг 4 — GigaChat-цепочки С `has_thoughts=True` (есть!)

**Их много: 6 897.** Разбивка: `GigaChat-3.5-432B-A28B` 5 005, `GigaChat-4-708B-A41B` 1 852,
`GigaChat-3-Ultra` 24, `GigaChat-2-Max` 16.

3 примера (типы — реальным `classify_thought(_strip_service_text(_extract_text(content)))`):

| chain (8 префикс) | model | n_thoughts | типы | пример content |
|---|---|---|---|---|
| `000b9c0f` | GigaChat-3.5-432B-A28B | 5 | Reflecting ×2, Other ×1, Planning ×1, Empty ×1 | `Created docx-...-step-01.docx with three Level 2 headings...` (len 445) |
| `000ba599` | GigaChat-3.5-432B-A28B | 1 | Completion ×1 | `Я не могу работать с файлами PowerPoint (.pptx)...` (len 134) |
| `001c8f78` | GigaChat-3.5-432B-A28B | 1 | Other ×1 | `I cannot process Excel files with the available tools.` (len 54) |

→ GigaChat **пишет текст** (планирование, завершение, отказы), он классифицируется таксономией.

---

## Шаг 5 — почему у части GigaChat всё же ~0: зависимость от харнеса

Покрытие мыслями по харнесам (новая выгрузка):

| harness | total | with_thoughts | % |
|---|---|---|---|
| openclaw | 6469 | 1562 | 24.1 |
| opencode | 2767 | 1880 | 67.9 |
| hermes | 2757 | 2117 | 76.8 |
| direct_mcp | 2279 | 790 | 34.7 |
| ouroboros | 2144 | 1996 | 93.1 |
| unknown | 1441 | 0 | 0.0 |

GigaChat × harness (ключевое):

| model | harness | total | wt | % |
|---|---|---|---|---|
| GigaChat-2-Max | openclaw | 2854 | 2 | 0.1 |
| GigaChat-2-Max | unknown | 300 | 0 | 0.0 |
| GigaChat-3-Ultra | unknown | 356 | 0 | 0.0 |
| GigaChat-3.5-432B-A28B | ouroboros | 1305 | 1199 | 91.9 |
| GigaChat-3.5-432B-A28B | hermes | 1737 | 1322 | 76.1 |
| GigaChat-3.5-432B-A28B | opencode | 1789 | 1237 | 69.1 |
| GigaChat-3.5-432B-A28B | openclaw | 2681 | 915 | 34.1 |
| GigaChat-3.5-432B-A28B | direct_mcp | 1382 | 332 | 24.0 |
| GigaChat-4-708B-A41B | ouroboros | 502 | 502 | 100.0 |

`GigaChat-2-Max` сосредоточен в `openclaw` (0.1%) и `unknown` (0%); `GigaChat-3-Ultra` —
на 92% в `unknown` (0%) → отсюда их ~0. У `GigaChat-3.5` покрытие внутри каждого харнеса
близко к общехарнесному → **пропуск мыслей — свойство харнеса/потока, не модели**.

---

## Ответ по формату

1. **`has_thoughts × model_identifier`** — см. Шаг 1 (24 строки). GigaChat-3.5-432B-A28B
   **55.7%**, GigaChat-4-708B-A41B **73.6%**, GigaChat-2-Max **0.5%**, GigaChat-3-Ultra **6.2%**;
   GigaChat-семейство в целом **45.2%** ≈ глобальные **46.7%** (8 345 / 17 857).

2. **Baseline:** GigaChat **с мыслями** — 1 637 / 3 249 (50.4%), avg `sum_thoughts`=1.62;
   **без мыслей** — 1 612. (Колонка `n_thoughts` = 0 всегда — не заполнена; считал сумму по типам.)

3. **GigaChat без thoughts (5 примеров):** `actions_json` содержит только tool calls
   (`read`/`read_file`/`bash`), `text_response` **не встречается**, у 2 из 5 нет действий (`[]`).

4. **GigaChat с thoughts: ЕСТЬ — 6 897 цепочек** (примеры: Planning/Completion/Other/Reflecting).

5. **Вердикт: АРТЕФАКТ ЗАГРУЗКИ/ЗАХВАТА (не поведение модели).**
   - Премиса «GigaChat не производит мысли» **опровергается данными** (baseline ~50%,
     новая выгрузка 55.7%/73.6% у крупных GigaChat).
   - «9 512 без мыслей» — **глобальная** цифра по всем моделям; GigaChat даёт 8 360 из них,
     но одновременно 6 897 GigaChat-цепочек **с** мыслями.
   - Пропуски системно зависят от **харнеса** (24.1% … 0%, разброс 93.1 п.п.) → selection/capture bias.
   - Частичный эффект **узкого фильтра**: `download_thoughts.py:30-33` жёстко берёт
     `event_type='output' AND stream_kind='tool_trace' AND length>2`; у моделей в «слепых»
     харнесах покрытие ~0, хотя в baseline (DB-пайплайн, шире потоков) у них было 55.8%/96%.
   - Изменение поведения модели данные **не подтверждают**: `GigaChat-3.5` покрытие даже выросло.

6. **Рекомендация для 5b:** это **артефакт**, а не валидный «поведенческий» `thoughts=0`.
   - **Нельзя** слепо классифицировать все 17 857, трактуя `thoughts=0` как «модель не думала»:
     нули смещены по харнесу (утечка harness в признаки).
   - Безопасно сейчас — **Option A** (8 345 с мыслями) и/или явный флаг `has_thoughts`.
   - Если нужны все 17 857 — сначала **расширить/проверить фильтр** `download_thoughts.py`
     (убрать жёсткую привязку к `stream_kind='tool_trace'`, добавить native/bridge-потоки),
     пересобрать `features_thoughts.parquet`, **потом** 5b.
   - «Чинить только из-за GigaChat» — не требуется: у крупных GigaChat покрытие в норме;
     чинить нужно **харнес-зависимый захват** в целом.

---

### Воспроизведение

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces
PYTHONPATH=.venv/lib/python3.12/site-packages:/tmp/stubs /run/host/usr/bin/python3.12 /tmp/analysis_ab.py
PYTHONPATH=.venv/lib/python3.12/site-packages              /run/host/usr/bin/python3.12 /tmp/supp.py
PYTHONPATH=.venv/lib/python3.12/site-packages              /run/host/usr/bin/python3.12 /tmp/step3.py
PYTHONPATH=.venv/lib/python3.12/site-packages:/tmp/stubs   /run/host/usr/bin/python3.12 /tmp/step4.py
```
(`/tmp/stubs/*` — заглушки `dotenv`/`sqlalchemy` только для импорта чистых функций `taxonomy.py`.)
