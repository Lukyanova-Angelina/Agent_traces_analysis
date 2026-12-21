# Ревизия фазы 3, таксономии/графа и CPA

Дата: 2026-12-04. Ревьюер: Cline. **Изменения кода не вносились**, пайплайны не запускались,
БД/`.env` не читались. Анализ — только по чтению исходников и существующих `.md`/CSV-метаданных.

Источники: `src/agent_traces/taxonomy.py`, `src/agent_traces/graphectory_pipeline.py`,
`src/agent_traces/cpa_full.py`, `STATE.md` (§3.x, CPA), `PHASE4A_REPORT.md` (§5),
`src/agent_traces/README_taxonomy.md`, `README_graphtectory.md`, `README_cpa.md`.

> **Состояние рабочего дерева.** `graphectory_pipeline.py` в git **изменён относительно тега
> `phase-3.2-graph-synced`** (`git diff` = фикс 3.2b + комментарии). Отчёт описывает **рабочую
> (пост-3.2b) версию** файла. `STATE.md`, `.gitignore`, `build_features.py`, `train.py`,
> `PHASE4A_REPORT.md`, `PHASE4B_REPORT.md` — тоже изменены/не закоммичены (но это вне задачи).

Номера строк — по текущему (рабочему) состоянию файлов.

---

## 0. Executive summary (TL;DR)

1. **Классификация на уровне одного `content` идентична** в обоих пайплайнах: граф импортирует
   `_extract_text`/`_strip_service_text`/`classify_thought` из `taxonomy.py` (`graphectory_pipeline.py:39-40`).
   Значит, **всё расхождение `taxonomy` vs `graph` — НЕ в регексах, а в наборе сообщений** (кто вообще
   попадает в классификацию) и в **пороге отсечения**, который реализован в ДВУХ разных местах по-разному.
2. **Два независимых расхождения**: (a) порог `len(text) > 5` (taxonomy, raw-строка, `taxonomy.py:866`) vs
   `len(text.strip()) <= 5` (graph, `graphectory_pipeline.py:319`); (b) ключ дедупликации
   `(chain, step, event_order, role)` (taxonomy, `:856-858`) vs `(step_attempt_id, md5(content))` (graph,
   `:504-519`). Оба дают системное «taxonomy ≥ graph» и объясняют наблюдаемый gap.
3. **CPA полностью автономен**: не импортирует `taxonomy`, строит эпизоды по `v_agent_trace_actions`,
   дублирует `extract_object`/`_get_command` третьим экземпляром, свои признаки в `chain_features.csv`
   **не пишет** (отдельные `episodes.csv`/`labelled.csv`).
4. **Есть тихие глотания ошибок**: `graphectory_pipeline.py:903-908` при исключении на цепочке **молча
   пропускает** попытку (`[skip cid]`), а не пишет причину в CSV; `cpa_full.py:289-290` при ошибке LLM
   пишет `_status:"error"` и продолжает.
5. **`tools_inside` в CPA вырожден** — всегда совпадает с `tool_name` (эпизод и определяется по равенству
   `action`), см. §5/§6.

Top-3 самых важных находок — в конце отчёта.

---
## 1. `taxonomy.py` — полный pipeline классификации мыслей

Точка входа: `run_thoughts_pipeline()` (`taxonomy.py:809-889`). Для действий — `run_actions_pipeline()`
(`:694-806`); здесь не разбирается детально (объект ревью — мысли), но замечу: `run_actions_pipeline`
пишет колонки `actonomy_legacy, actonomy, subaction, coala` и **не пишет `coala_legacy`**, а
`PHASE4A_REPORT.md:33` перечисляет `coala_legacy` среди колонок actions-CSV (см. §6, low).

### 1.1. SQL-выборка сообщений (`:824-843`)
```
SELECT ... f.role, f.content, f.native_agent_session_key
FROM v_agent_trace_full f
JOIN v_chain_attempts c ON c.chain_attempt_id = f.chain_attempt_id
WHERE f.role = 'assistant'
  AND f.content IS NOT NULL
  AND c.valid_for_scoring IS TRUE
ORDER BY f.chain_attempt_id, f.step_index, f.trace_stream_id, f.event_order
```
- Фильтр `valid_for_scoring IS TRUE` — через `JOIN v_chain_attempts` (`:838,841`) (в view нет колонки).
- `is_canary` НЕ фильтруется (как и решено).
- `stream_kind` НЕ фильтруется на уровне SQL (используется только в дедупе по приоритету).
- `ORDER BY` (`:842`) **не содержит** `step_attempt_id` и не является строгим общим порядком
  (`event_order` задан внутри `trace_stream_id`).

### 1.2. Дедупликация (`:851-859`)
```python
prio = {"native": 0, "tool_trace": 1, "bridge": 2}          # :852
df["_prio"] = df["stream_kind"].map(prio).fillna(99)         # :853
df = df.sort_values("_prio").drop_duplicates(
        subset=["chain_attempt_id","step_attempt_id","event_order","role"],  # :856-857
        keep="first")                                        # :858
```
- Ключ дедупа **без `trace_stream_id`** и **без `content`** → разные события из разных потоков с
  одинаковым `event_order` схлопываются; наоборот, одно и то же сообщение в разных потоках с
  РАЗНЫМИ `event_order` **остаётся дважды** (см. §4).
- Приоритет потока native > tool_trace > bridge.

### 1.3. Извлечение текста `_extract_text(content)` (`:610-652`)
- `None` → `""` (`:622-623`).
- `str`: `s = content.strip()`; если `s` начинается с `{`/`[` — `json.loads` → рекурсия; **иначе
  возвращается `content` (RAW, без strip)** (`:624-633`). JSON-подобная, но невалидная строка
  (напр. `"[step 1] ..."`) возвращается как обычный текст (`:630-631`).
- `dict`: не-текстовые типы `tool_use/tool_call/toolcall/function_call/function/tool_result`
  (`_NON_TEXT_BLOCK_TYPES`, `:564-566`) → `""` (`:635-637`); иначе `content["text"]` если str
  (`:638-639`), `content["parts"]` (`:640-641`) или `content["content"]` (`:642-643`); иначе `""`
  (`:644`) → **Empty, не Other**.
- `list`: рекурсивно по блокам, пустые пропускаются, склейка `_join_parts` (`:645-651`).
- `_join_parts` (`:576-607`): каждый блок `strip()` (`:596`), блок после конца предложения
  (`_SENTENCE_END_RE`, `:570`) или блок-элемент списка (`_LIST_ITEM_RE`, `:573`) → с `\n`, иначе —
  через пробел; пустой блок → разделитель абзаца. **Следствие:** для контента-строки текст НЕ strip,
  для контента-списка — блоки strip-аются по краям.

### 1.4. Очистка `_strip_service_text(text)` (`:663-691`)
- Не-str → возврат как есть (`:673-674`); пустое → как есть (`:676-677`).
- `== "NO_REPLY"` → `""` (`:680-681`).
- Только `MEDIA:<файл>` (`_MEDIA_TOKEN_RE`, `:658`; после вырезания токенов не осталось текста) → `""`
  (`:684-685`).
- Только битые токены `<unk>`/`<|...|>` (`_BROKEN_TOKEN_RE`, `:659`; допустимы пробелы/пунктуация
  `_SERVICE_FILLER_RE`, `:660`) → `""` (`:688-689`).
- Иначе — **исходный текст без изменений** (`:691`). Отказы модели («I cannot help») НЕ трогаются →
  остаются `Other`.

### 1.5. Порог отсечения (`:866`)
```python
df["text"] = df["text"].apply(_strip_service_text)   # :865
df = df[df["text"].str.len() > 5].copy()             # :866  ← RAW length!
```
- Отсечение `> 5` применяется к **сырой** длине строки (после `_strip_service_text`, но
  `_strip_service_text` не strip-ит содержательный текст). Для контента-строки с пробелами по краям
  длина завышается → такая строка проходит порог и попадает в CSV.
- Пустая строка (`""`) и служебные токены имеют `len 0` → отсекаются.

### 1.6. Классификация `classify_thought(text)` (`:512-560`)
- Пустой/не-str/только пробелы → `{"thought_type":"Empty", ...}` (`:520-526`). **Из-за `:866` такие
  строки почти не попадают, НО whitespace-only длиной > 5 (напр. `"       "`) проходит фильтр и
  записывается как `Empty`** (см. §6, medium).
- `text_lower = text.lower()`; для каждого типа из `THOUGHT_PATTERNS` (`:461-509`) считается число
  сработавших паттернов `scores[ttype]` (`:531-537`); тип `Other` пропускается.
- Приоритет при равенстве score (`:539-540`): `Reflecting 5 > Planning 4 > Reasoning 3 >
  Verification 2 > Completion 1 > Other 0`; выбор — `max(scores.items(), key=(score, priority))` (`:548`).
- Если ни один паттерн не сработал → `Other`, `confidence=0.0` (`:542-546`).
- Иначе `confidence = min(1.0, scores[best]/sum(scores))`, округление до 0.01 (`:550-551`).
- `first_sentence` — первое предложение до `[.!?]\s`, ≤200 символов (`:553`).
- **Regex:** `\b`-границы у английских паттернов; русские — только в `Verification`/`Completion`
  (`:495,506`). Паттерн Planning `^\s*(1\.|2\.|-|\*)\s` (`:474`) и `(plan|strategy|...)\s*:` (`:473`)
  срабатывают на любом lower-тексте.

### 1.7. Edge-кейсы (сводка)
| Кейс | Обработка | Строки |
|---|---|---|
| `content=None` | `""` → отсечён `:866` (в графе → Empty) | `:622-623`, `:866` |
| `tool_use`-only | `""` → Empty/отсечён | `:635-637` |
| `NO_REPLY`/`MEDIA:*`/`<unk>`/`<|...|>` | `""` → Empty/отсечён | `:680-689` |
| whitespace-only, len>5 | **проходит `:866`, записывается как `Empty`** | `:866`, `:520` |
| контент-строка с пробелами по краям | raw len → может пройти порог в CSV, но Empty в графе | `:624-633`, `:866` vs `:319` |
| отказы модели | остаются `Other` | `:691` |
| невалидный JSON-текст | возвращается как есть | `:630-631` |

---
## 2. `graphectory_pipeline.py` — как считаются мысли

Импорт единого источника: `from taxonomy import _extract_text, _strip_service_text, classify_thought`
(`:39-40`). Своих ключевых слов у графа нет.

### 2.1. Загрузка сообщений (`FULL_SQL_TEMPLATE`, `:115-127`)
```
FROM v_agent_trace_full
WHERE role IN ('tool', 'assistant', 'user')   -- :125
  AND chain_attempt_id IN (/*IDS*/)
```
- Цепочки берутся из `CHAIN_SQL` (`:88-100`): `v_chain_attempts WHERE valid_for_scoring IS TRUE AND
  model_identifier IS NOT NULL AND harness IS NOT NULL`. То есть `valid_for_scoring` приходит из
  `CHAIN_SQL`, а не из `FULL_SQL`.
- `stream_kind` в запрос НЕ добавлен в этом шаблоне, но в цикле `build_graph` при дедупе results
  используется `r["stream_kind"]` (`:440`) — значит, колонка приходит из view (в SELECT `:119` есть
  `stream_kind`). Для thoughts `stream_kind` не используется.
- Данные тянутся **чанками** по `chain_attempt_id` (`:863-882`), `full_df` разбивается на группы по цепочке
  (`:889-892`).

### 2.2. Обход и классификация мыслей (`:501-543`)
```python
if full_rows:
    seen_user, seen_assistant = set(), set()                 # :504
    ...
    for r in full_rows:                                      # :507 (порядок = как пришло из БД)
        role = r["role"]
        ch = hashlib.md5(str(r["content_json"]).encode()).hexdigest()   # :509
        if role == "user":   ... dedup (step_attempt_id, ch) → n_user   # :510-514
        elif role == "assistant":                            # :515
            h = (r["step_attempt_id"], ch)                   # :516
            if h not in seen_assistant:                      # :517
                seen_assistant.add(h); n_assist += 1         # :518-519
                tt = _thought_type_of(r["content_json"])     # :523
                if tt == "Planning":  n_plan += 1            # :524-535
                elif ... Reflecting/Reasoning/Verification/Completion/Other
```
- Дедуп **только по `(step_attempt_id, md5(content_json))`** (`:516`) — **без `chain_attempt_id`**
  (он неявен: `build_graph` вызывается на цепочку, `f_rows = f_by_chain.get(cid, ...)`, `:902`),
  **без `event_order`**, **без `stream_kind`**.
- `n_assistant_messages` = число уникальных `(step, content)` (включая `Empty`-реплики) (`:537`).
- `_thought_type_of` (`:301-321`): `text = _strip_service_text(_extract_text(content_json))`;
  `if not text or len(text.strip()) <= 5: return "Empty"` (`:319`); иначе
  `classify_thought(text)["thought_type"]` (`:321`).
- Счётчики (`:524-535`): Planning/Reflecting/Reasoning/Verification/Completion/Other. **`Empty` ни в один
  счётчик не входит** — это `else`-ветка (нет ветки → не инкрементируется).

### 2.3. Запись в graph attributes и знаменатели `frac_*`
- Присваиваются `g.graph[...]` (`:536-543`); без `full_rows` — `None` (`:544-549`).
- `n_assistant_messages`/`n_user_messages` и `n_*_thoughts` выносятся в результат `extract_metrics`
  (`:728-739`).
- `_frac_thoughts(g, key)` (`:571-577`) = `g.graph[key] / g.graph["n_assistant_messages"]`, `None` если
  `n` пусто/0 или значение `None`. Значит, **знаменатель `frac_*_thoughts` — ВСЕ дедуплицированные
  реплики ассистента, включая `Empty`** (совпадает с комментарием STATE.md).
- Порог `len(text.strip()) <= 5` стоит РОВНО в одном месте — `graphectory_pipeline.py:319`.

### 2.4. Что граф НЕ делает при подсчёте мыслей
- Не фильтрует `stream_kind`.
- Не использует `event_order` в дедупе (в отличие от taxonomy).
- Не различает пустой/служебный/короткий — всё это `Empty` и просто игнорируется.
- Ошибка на любой цепочке → `try/except` (`:903-908`) → цепочка **не пишется** в CSV.

---
## 3. Синхронизация: что общее, что раздельное

### 3.1. Таблица: функция → где живёт
| Функция | `taxonomy.py` | `graphectory_pipeline.py` | Статус |
|---|---|---|---|
| `_extract_text` | определена `:610-652` | **импортируется** (`:40`) | 🟢 общая (единый источник) |
| `_strip_service_text` | определена `:663-691` | **импортируется** (`:40`) | 🟢 общая |
| `classify_thought` | определена `:512-560` | **импортируется** (`:40`) | 🟢 общая |
| `THOUGHT_PATTERNS` | определён `:461-509` | не используется напрямую | 🟢 (через импорт) |
| `_join_parts` | определена `:576-607` | не импортируется (нужна только `_extract_text`) | 🟢 (внутри общей) |
| `_thought_type_of` (обёртка) | — | **своя** `:301-321` | 🟡 обёртка + **свой порог** `:319` |
| Порог `len <= 5` | `:866` (`str.len() > 5`, raw) | `:319` (`len(text.strip()) <= 5`) | 🔴 **разные** |
| Дедуп мыслей | `:856-858` (`(chain,step,event_order,role)`) | `:516` (`(step, md5(content))`) | 🔴 **разные** |
| `get_command` | `:284-305` | **своя** `_get_command` `:158-166` | 🔴 дубль (2 копии) |
| `extract_object` | — (нет) | **своя** `:179-211` | 🔴 дубль + `cpa_full.extract_object` (3-я копия) |
| `parse_args` | — (нет; `get_command` сам парсит) | **своя** `:148-155` | 🔴 дубль + `cpa_full.parse_args` |
| `canon_path` | — (нет) | `_canon_path` `:169-176` | 🔴 дубль (`cpa_full.canon_path` `:121-123`) |
| `classify_status` | — | **своя** `:215-228` | 🟡 только граф (в taxonomy статус не классифицируется) |
| Act-ONOMY / CoALA | `:26-453` | — | 🟡 только taxonomy |
| XEPV-группы `tool_to_group` | — | **своя** `:273-288` | 🟡 только граф |
| execution chains | — | **своя** `:364-399` | 🟡 только граф |

### 3.2. Что **должно было** быть общим, но не стало
1. **Порог и решение «пусто/коротко»** живут в ДВУХ местах и по-разному: `taxonomy.py:866` (raw `> 5`) и
   `graphectory_pipeline.py:319` (strip `<= 5`). Правильнее — одна функция
   (`is_meaningful(text)` в taxonomy), которую вызывают оба.
2. **Дедупликация мыслей** реализована независимо (и по-разному) — см. §4. Общий хелпер дедупа
   устранил бы расхождение.
3. **`_get_command`/`parse_args`/`extract_object`/`canon_path`** — три независимых реализации в
   `taxonomy.py`, `graphectory_pipeline.py`, `cpa_full.py` (`cpa_full.py:121-155`). Различия:
   - `graphectory.extract_object` (`:179-211`) возвращает `None` при отсутствии ключей;
     `cpa_full.extract_object` (`:137-155`) возвращает `""`.
   - `graphectory._get_command` (`:158-166`) возвращает `None`; `taxonomy.get_command` (`:284-305`)
     возвращает `""` и умеет парсить строковый JSON-аргумент; `cpa_full._get_command` (`:126-134`)
     возвращает `None` и не парсит строку.
   - `_canon_path` (`:169-176`) дополнительно возвращает `None`, если после обрезки пусто;
     `cpa_full.canon_path` (`:121-123`) — без этого.
   Это не влияет на мысли, но влияет на CPA-эпизоды и на same_object/retrieved-признаки, если их
   когда-нибудь сведут.
4. **`tool_to_group` (XEPV, граф)** и **`ACTION_TO_ACTONOMY`/`ACTION_TO_SUBACTION` (taxonomy)** —
   разные оси, но пересекаются по смыслу: и там, и там есть shell+чтение → X / Retrieval
   (`graphectory_pipeline.py:270,282` vs `taxonomy.py:278,331`). Regex `_SHELL_READ_RE` скопирован
   буквально (`graphectory_pipeline.py:270` vs `taxonomy.py:278`) — при правке одной копии вторая
   останется старой.

---
## 4. Где именно расходится — построчно

Ключевой факт: **на одном и том же `content` обе стороны дают ОДИН И ТОТ ЖЕ тип**, потому что
`classify_thought` — одна функция (`taxonomy.py:39-40`). Регексы, приоритеты, `confidence`, `first_sentence`
не отличаются. Значит, divergence накапливается ДО классификации.

### 4.1. Разные пороги
| | taxonomy | graph |
|---|---|---|
| код | `df[df["text"].str.len() > 5]` (`:866`) | `if not text or len(text.strip()) <= 5: return "Empty"` (`:319`) |
| длина | **raw** (по `str.length` всей строки) | **strip** |
| эффект | whitespace-only/пробелы по краям длиной >5 **остаются** (→ `Empty` или `Other`) | такие же → `Empty`, в счётчики не идут |

- Строка `"       "` (7 пробелов): taxonomy → `str.len()=7 > 5` → попадает в CSV как `Empty`
  (`classify_thought` вернёт Empty из-за `not text.strip()`, `:520`); graph → `len("".strip())`? нет:
  `len(text.strip())=0 <= 5` → `Empty`, не считается. **taxonomy: строка в CSV есть; graph: нет.**
- Строка `"  Because x  "`: taxonomy raw=13>5 → классифицируется (Reasoning); graph strip=9>5 →
  классифицируется (Reasoning). Тут тип совпадает, но такие же короткие `"  ok  "` дают расхождение
  (taxonomy → `Other`? нет — «ok» не матчит паттерны → `Other`; graph strip=2<=5 → `Empty`).
- **Вклад в gap:** весь прирост `Other` в CSV (+234 по known gap) объясняется именно этим — короткие
  whitespace-паттерн-не-сработавшие строки, которые taxonomy оставляет как `Other`/`Empty`, а graph гасит
  в `Empty`.

### 4.2. Разные наборы сообщений (дедуп + отбор)
| | taxonomy | graph |
|---|---|---|
| ключ дедупа | `(chain_attempt_id, step_attempt_id, event_order, role)` (`:856-858`) | `(step_attempt_id, md5(content_json))` (`:516`) |
| порядок | sort by `_prio` native→bridge (`:853-854`) | порядок строк БД (`:507`), `keep=first` по факту |
| учитывает `content` | нет | да (hash) |
| учитывает `event_order` | да | нет |
| учитывает `stream_kind` (приоритет) | да | нет |

Механизмы расхождения:
1. **Дубли across-streams с разным `event_order`.** Если одно и то же сообщение присутствует в native и,
   например, в bridge/tool_trace с РАЗНЫМИ `event_order`, то:
   - taxonomy: ключи `(step, eo_native)` и `(step, eo_bridge)` различаются → **сообщение остаётся ДВАЖДЫ**;
   - graph: hash одинаков → **остаётся ОДИН РАЗ**.
   → **taxonomy ≥ graph**, и прирост сосредоточен в тех типах, чьи сообщения дублируются по потокам.
2. **Схлопывание across-streams с одинаковым `event_order`.** Если разные потоки нумеруют одинаково,
   taxonomy оставит один (native), graph — тоже один (hash). Совпадает.
3. **Разные `content` при одинаковом `event_order` и `stream_kind`.** taxonomy схлопнёт (keep first),
   graph оставит оба → тут graph ≥ taxonomy (противонаправленный эффект, но слабее).
4. **Набор попыток может отличаться.** taxonomy берёт любую `valid_for_scoring`-попытку из JOIN;
   graph — только попытки, для которых `build_graph` не бросил исключение и был хотя бы один action
   (`:897-901` `continue` без записи). Попытка с ассистентскими мыслями, но БЕЗ tool-действий:
   в taxonomy попадёт (если есть content), в graph — нет (если не `--include-empty`). Это добавляет
   строки в CSV taxonomy, которых в графе нет вообще. **Отдельно:** CSV-артефакты могут быть из разных
   прогонов (см. §7), что само по себе даёт шум в сравнении.

### 4.3. Иные потенциальные расхождения
- **jsonb-объект vs `content::text`.** taxonomy читает `f.content` (jsonb → psycopg2 отдаёт Python-объект
  или строку), graph читает `content::text` (строка). `_extract_text` терпим к обоим, НО:
  - jsonb-`null` в graph станет строкой `"null"` → `_extract_text("null")` = `"null"` (4 символа ≤5 →
    Empty); в taxonomy `content` может прийти как `None` → `""` (тоже Empty). Тип совпадает, но это
    демонстрирует хрупкость.
  - скалярная jsonb-строка `"Because x"` в graph станет `"\"Because x\""` (с кавычками) — `_extract_text`
    вернёт строку С кавычками (первый символ `"` не в `{[`), в taxonomy — без кавычек. Регексы и порог
    не чувствительны, но `first_sentence` отличается.
- **Невалидный JSON-текст** (`":630-631"`) возвращается как есть в обоих (одинаково).
- **`_join_parts` strip-ает блоки списка, но не одиночную строку** (`:596` vs `:624-633`) → для одного и
  того же контента, представленного строкой vs списком, пороговое сравнение может отличаться.

### 4.4. Оценка «~490 лишних Reasoning» в CSV taxonomy
Точную потиповую разбивку без join по `content` (БД) дать нельзя, но механика такова:
- **+234 к `Other`** — это эффект порога (raw `len(text)` vs `len(text.strip())`), §4.1.
- **Остаток ~635 строк** (в т.ч. **+490 Reasoning**) даёт **дедуп-эффект** (§4.2, механизм №1):
  taxonomy оставляет дубликаты сообщений, пришедших из разных потоков с разными `event_order`, а graph
  схлопывает их по хэшу контента. Reasoning-тексты — это, как правило, **длинные** объяснения
  («because/therefore/this means»), которые часто переиздаются харнесами по потокам (напр. дополнительная
  запись tool_trace/bridge), тогда как короткие Completion/Planning-«Done»-строки дублируются меньше либо
  гасятся порогом. Поэтому весь «лишний» объём концентрируется в Reasoning.
- **Гипотеза, требующая проверки на данных** (без запуска пайплайна): если собрать по
  `thoughts_with_taxonomy.csv` группы с одинаковым `text` в рамках одного `step_attempt_id`, их доля
  среди Reasoning должна быть заметно выше средней — тогда +490 объясняется именно дублями. Это можно
  сделать read-only на существующих CSV (`groupby([chain, step, text]).size()`), не ходя в БД.
- Альтернативная часть вклада — попытки с мыслями без действий (§4.2, п.4), но она скорее добавит в
  другие типы, не только в Reasoning.

**Вывод по §4:** primary-причина — **разный ключ дедупа** (taxonomy event_order vs graph content-hash),
secondary — **разный порог** (raw vs strip). Регексы/приоритеты идентичны и к gap отношения не имеют.

---
## 5. `cpa_full.py` — что это и как работает

CPA (Canonical Procedural Actions) — третья, независимая формализация: **не мысли и не структурный граф**,
а **эпизоды процедурных функций**, которые размечает LLM (open-induction → codebook). Источник —
`v_agent_trace_actions`. `taxonomy.py` НЕ импортируется.

### 5.1. Что такое «эпизод процедурной функции» здесь
Определение в терминах событий (`build_episodes`, `:158-170`):
> эпизод = **максимальная серия подряд идущих (в порядке SQL) вызовов инструментов с одинаковым
> `(action, object, step_index)`**.

- Порядок задаёт `ACTIONS_SQL` (`:61-67`):
  `ORDER BY chain_attempt_id, step_index, trace_stream_id, event_order, action_block_index`.
- Для каждого действия считается `obj = extract_object(parse_args(arguments))` (`:162`, `:137-155`):
  путь файла (`file_path`/…/`path`/`target` → `file:<canon>`), команда (`command/cmd/script` → `cmd:...`),
  `url`, `query/pattern/sheet_name`.
- Ключ `k = (a["action"], obj, a["step_index"])` (`:163`). Смена ключа запускает новый эпизод (`:164-168`).
- **Эпизод — это «процедурная функция»**: однотипная повторяющаяся операция (напр. «прочитать N секций
  файла»), которую LLM описывает четырьмя полями (proximal_goal / principal_output / state_change /
  preconditions; `FIELDS`, `:27`, промпт `LABEL_SYSTEM`, `:36-47`).

### 5.2. Функции/классы и что считают
| Сущность | Строки | Что делает |
|---|---|---|
| `parse_args` | `:113-118` | JSON-строка → dict; при ошибке `{}` |
| `canon_path` | `:121-123` | обрезка `/workspace/` |
| `_get_command` | `:126-134` | `command/cmd/script` (str/list) |
| `extract_object` | `:137-155` | канонический объект (file/cmd/url/query/sheet) |
| `build_episodes` | `:158-170` | нарезка на эпизоды по `(tool,obj,step)` |
| `episode_row` | `:173-187` | строка эпизода (метрики, см. 5.3) |
| `cmd_extract` | `:190-217` | чтение chains CSV + `v_agent_trace_actions`, запись `episodes.csv` |
| `cmd_sample` | `:221-247` | стратификация (топ-пары/A/B/C/D_long/E_errors), `sample.csv`/`pilot.csv` |
| `validate` | `:251-258` | проверка ответа LLM (abstain / missing_field / bad_label / ok) |
| `cmd_label` | `:269-295` | LLM-разметка, докачка, `proposals.jsonl` |
| `fuzzy_match` | `:308-311` | difflib fallback (opt-in `--fuzzy`) |
| `cmd_consolidate` | `:314-394` | кодбук функций, `labelled.csv` |
| `cmd_report` | `:398-417` | частоты, утечка имени инструмента, причины abstain |
| `cmd_agreement` | `:420-431` | формула A по эпизодам |

### 5.3. `episode_row` — поля (`:173-187`)
- `episode_id` = индекс по порядку (`:214-215`); `n_actions` = длина серии (`:179`).
- `event_order_first` = `acts[0]["event_order"]` (`:181`); `event_order_last` = `acts[-1]["event_order"]`
  (`:182`). **Могут быть `NULL`**, если в данных `event_order` null (тихой подстановки нет).
- `tools_inside = "|".join(sorted({a["action"] for a in acts}))` (`:176,186`). Так как эпизод определён
  по равенству `action`, это множество **всегда одноэлементно** → `tools_inside == tool_name`.
- `statuses` = объединённые статусы через `|` (`:183`); `unique_args` = число уникальных первых 200
  символов аргументов (`:184`); `sample_args` = первые 300 символов первого аргумента (`:185`).

### 5.4. Поток данных
`chain_features.csv` (граф) → `extract` (читает `n_actions`, фильтрует `>0`, `:193-195`) →
`episodes.csv` → `sample` → `label` (LLM) → `consolidate` → `codebook.json` / `labelled.csv` →
`report` / `agreement`.
- `cmd_extract` **сам в `v_chain_attempts` не ходит** — фильтр `valid_for_scoring` приходит через входной
  CSV (`:191-192`). Это прямо задокументировано.
- `ACTIONS_SQL` (`:61-67`) **не содержит** condition `valid_for_scoring IS TRUE` — полагается на входной CSV.
  Если запустить `extract` на нефильтрованном CSV — фильтра не будет.

### 5.5. Связь с `taxonomy.py` и `graphectory_pipeline.py`
- **Общих функций НЕТ.** `cpa_full.py` не импортирует ни taxonomy, ни graph.
- **Общие данные — только `v_agent_trace_actions`** (и опосредованно `chain_features.csv`).
  `v_agent_trace_full` (мысли/роли) не используется.
- Дубли с graph: `extract_object`, `_get_command`, `parse_args`, `canon_path` (см. §3.2). Различия
  в возвратах (`None` vs `""`) и в `canon_path`.
- **Признаки CPA в `chain_features.csv` НЕ попадают.** Отдельные артефакты: `episodes.csv` (21 МБ),
  `cpa_labelled.csv`, `codebook_v0.6.json`, `proposals.jsonl`, `sample*.csv`. Чтобы свести с графом,
  нужна агрегация `labelled.csv` по `chain_attempt_id` (напр. доли CPA-меток) — сейчас этого шага нет.

---
## 6. Подозрительные места / потенциальные баги

### HIGH
> ✅ **Снято — закрыто в `858592cf` (фаза pre-load, 2026-12-06).** Все три HIGH исправлены;
> см. раздел «Что исправлено по итогам ревизии» ниже (#1 silent skip → `graph_skips.csv`;
> #2 двойной порог → `is_meaningful_text`; #3 разные ключи дедупа → единый
> `taxonomy.dedup_thoughts`, подтверждено разведкой B1–B3: `build_graph` вызывает
> `dedup_thoughts`, ключ `(chain_attempt_id, step_attempt_id, md5(canon(content)))`).
> Список ниже оставлен как история находок на момент ревизии.

1. **Порог `len <= 5` в двух разных местах и по-разному.** `taxonomy.py:866` (`str.len() > 5`, raw) vs
   `graphectory_pipeline.py:319` (`len(text.strip()) <= 5`).
   *Чем грозит:* CSV taxonomy содержит whitespace-only и пробельно-обрамлённые строки, которых в графе
   нет; классификации «Empty vs Other» расходятся (в т.ч. `Empty`-строки в `thoughts_with_taxonomy.csv`).
   *Фикс (описание):* вынести в taxonomy единую `is_meaningful_text(t) -> bool` (strip + длина + не
   служебный токен) и вызывать её и в `run_thoughts_pipeline`, и в `_thought_type_of`.

2. **Разный ключ дедупликации мыслей.** `taxonomy.py:856-858`
   (`(chain,step,event_order,role)`, приоритет потока) vs `graphectory_pipeline.py:516`
   (`(step,md5(content))`).
   *Чем грозит:* `n_*_thoughts` в графе систематически НИЖЕ, чем в `thoughts_with_taxonomy.csv`
   (наблюдаемый known gap: `Other` 1737 vs 1971, `Reasoning` 813 vs 1303, сумма 11567 vs 12436).
   *Фикс:* один общий хелпер дедупа (например, по `(chain,step,event_order,content_hash)` с приоритетом
   native>tool_trace>bridge), используемый обоими пайплайнами.

3. **`graphectory_pipeline.py:903-908` тихо пропускает цепочку при исключении.**
   `except Exception as e: print("[skip {cid}] ...")` — строка в CSV НЕ пишется, ошибка только в stderr.
   *Чем грозит:* скрытая потеря попыток/признаков; расхождение числа строк с ожидаемым (4127 в 4a —
   это «сколько записалось», а не «сколько было»); при `--resume` повторится, но причина не сохраняется.
   *Фикс:* писать `chain_attempt_id` + тип/сообщение ошибки в отдельный `_errors.csv`/лог, чтобы потеря
   была видна; при необходимости — колонку-флаг в основном CSV.

### MEDIUM
4. **`cpa_full.py:176,186` — `tools_inside` вырожден** (всегда одно значение = `tool_name`), т.к. эпизод
   строится по равенству `action`. *Чем грозит:* бессмысленный признак, вводит в заблуждение при анализе
   (название обещает список инструментов внутри эпизода). *Фикс:* либо расширить определение эпизода
   (напр. группировать по `step_index`/непрерывности без равенства `action`), либо переименовать поле и
   удалить из вывода; либо реально набирать множество инструментов между `event_order_first..last`.

5. **`cpa_full.py:181-182` — `event_order_first`/`last` могут быть `NULL`** (нет дефолта/проверки).
   *Чем грозит:* пустые значения в `episodes.csv`; при последующем парсинге/сортировке — сюрпризы.
   *Фикс:* явно документировать/логировать NULL-случаи или подставлять sentinel.

6. **Порог `is_meaningful` не применяется к `n_assistant_messages`.** Граф считает знаменатель
   `frac_*_thoughts` по ВСЕМ репликам, включая `Empty` (`:537,571-577`). Это осознанное решение, но
   `frac_*_thoughts` тогда зависит от того, как harness сериализовал пустышки, а не от смысла.
   *Чем грозит:* доли несравнимы между харнесами с разной плотностью `Empty`-реплик.
   *Фикс:* при желании — считать знаменатель от «непустых» реплик, либо добавить отдельный признак
   `frac_empty_assistant`.

7. **`taxonomy.py:866` пишет `Empty`-строки в CSV.** Классификация `classify_thought` возвращает `Empty`
   (`:520`), а фильтр `str.len() > 5` whitespace-only не всех отсекает.
   *Чем грозит:* `thoughts_with_taxonomy.csv` содержит категорию, которой «не должно быть» по STATE.md;
   если на этом CSV считать распределение типов — появится `Empty`, и «Other=1971» может включать/не
   включать такие строки.
   *Фикс:* фильтровать после strip (`text.str.strip().str.len() > 5`) и/или исключать `Empty` явно.

8. **Дубли `extract_object`/`_get_command`/`parse_args`/`canon_path`** в трёх файлах (§3.2) с разными
   контрактами (`None` vs `""`, разный `canon_path`). *Чем грозит:* рассинхрон при правках; CPA-эпизоды и
   graph-объекты будут отличаться. *Фикс:* вынести в общий `utils.py`.

9. **`_SHELL_READ_RE` скопирован** (`taxonomy.py:278`, `graphectory_pipeline.py:270`), плюс
   `_SHELL_TOOLS` есть только в графе; `refine_by_arguments`/`tool_to_group` независимо определяют
   «shell-чтение». *Чем грозит:* правка одной копии не попадёт в другую → actonomy и XEPV разойдутся.
   *Фикс:* единый источник.

### LOW
10. **`taxonomy.py:852-853` `prio` неполный.** `{native, tool_trace, bridge}`; `stderr`/`stdout`/
    `session_db`/`model_bridge` → `fillna(99)`. Поток `model_bridge` не имеет приоритета (хотя по смыслу
    это резервный канал). *Чем грозит:* при отсутствии native/tool_trace/bridge порядок среди «прочих»
    определит произвольная строка БД. *Фикс:* явно описать приоритет для всех `stream_kind` или
    документировать.

11. **`cpa_full.py:289-290` тихо конвертирует ошибку LLM в `_status:"error"`** и продолжает.
    *Чем грозит:* незаметная потеря эпизодов при `consolidate` (учитываются только `_status=="ok"`).
    *Фикс:* счётчик ошибок и предупреждение в конце; при желании — retry.

12. **`load_done_ids` (`graphectory_pipeline.py:787-792`)** при битом CSV вернёт пустое множество →
    `--resume` перезапишет уже готовые строки **дублями**. *Чем грозит:* дубли `chain_attempt_id` в CSV
    (ломает PK-предположение 4a «дублей 0»). *Фикс:* при ошибке чтения завершаться с ошибкой, а не
    стартовать заново молча.

13. **`cpa_full.py:216` `pd.DataFrame(rows).to_csv(...)`** при нуле эпизодов запишет пустой CSV без
    заголовков. *Чем грозит:* следующий шаг (`sample`) упадёт на отсутствии колонок. *Фикс:* явные
    `columns=...` при пустом результате.

14. **`taxonomy.py:730-731` `t[0]`/`t[1]` из `df.apply`** требуют непустого df; при пустом
    `v_agent_trace_actions` распаковка упадёт. README_taxonomy оговаривает это (риск не закрыт).
    *Фикс:* ранний выход при `df.empty`.

15. **`graphectory_pipeline.py:440-442` дедуп results** идёт по `(step_attempt_id, tool_call_id)`, а
    приоритет снова из `stream_kind` — потенциально тот же класс расхождения, что у мыслей, но это
    отдельная (echo) сущность, не thoughts. Замечание на будущее для консистентности.

---
## 7. Ограничения и known gaps

### 7.1. Нерешённое (не блокер для 4a/4b, но требует внимания)
- **Gap `taxonomy` vs `graph` (869 строк, +490 Reasoning).** Причины — §4 (дедуп + порог). **Не блокер
  для 4a (по STATE.md/PHASE4A).** Но: `n_reasoning_thoughts` в признаках графа и `Reasoning` в CSV
  taxonomy — это РАЗНЫЕ числа; при интерпретации feature importance нельзя смешивать.
- **`Empty`-строки в `thoughts_with_taxonomy.csv`** (whitespace-only, len>5) — потенциально неучтённый
  класс в распределениях.
- **Отсутствие общего дедупа** → `n_*_thoughts` графа нельзя считать точным отражением
  `thoughts_with_taxonomy.csv`.
- **CPA не связан с features:** у CPA есть свои артефакты, но в `features.parquet`/`chain_features.csv`
  CPA-признаков нет. Неясно, планируется ли их агрегировать по `chain_attempt_id`.
- **`is_canary` как ковариата** пока не в признаках (заявлено как Phase 4-задача в STATE.md, отложено
  до новой выгрузки).
- **`dataset_task_id` отсутствует** в выгрузке → group split деградирует (fallback на
  `chain_attempt_id`); это указано в PHASE4A/STATE, но влияет на честность оценок.

### 7.2. Что НЕ проверено и требует новых данных/прогона
- **Точная потиповая разбивка gap** (join `thoughts_with_taxonomy.csv` × `chain_features.csv` по
  `chain_attempt_id` + по `content`). Можно сделать read-only по CSV (без БД): сравнить дубли текстов
  внутри `step_attempt_id` (§4.4).
- **Откуда `Event`/`model_error`** и прочие статусы в `action_status` (README_graphtectory оговаривает
  это как непроверенное; `classify_status` `:215-228` знает только фиксированный список).
- **Язык мыслей по моделям** (доля кириллицы) — английские regex могут недооценивать Reasoning на
  русскоязычных моделях (README_taxonomy п.4).
- **Покрытие инструментов** всеми харнесами (непокрытые → `Other`; сбор списка не сделан).
- **`stream_kind`-приоритет для `model_bridge`/`session_db`** — не определён (§6, low).
- **Список `tools_inside` в CPA** — текущая семантика вырождена; нужно решить, что под ней имелось в виду.

### 7.3. Что НЕ блокер (явно)
- Расхождение 3.2b (суммы `n_*_thoughts`) — **не блокер** (STATE.md:101, PHASE4A §5).
- `n_cycles = 0` (все рёбра вперёд) — известно и задокументировано (README_graphtectory п.1).
- Отсутствие `dataset_task_id`/`is_canary` в выгрузке — отложено до новой выгрузки.
- Канарейки включены в выборку намеренно (ковариата в будущем).

### 7.4. Проверки, которые стоит сделать на новых данных (read-only, БЕЗ запуска здесь)
1. Убедиться, что `thoughts_with_taxonomy.csv` и `chain_features.csv` — из **одного** прогона/выгрузки
   (совпадает ли набор `chain_attempt_id`).
2. Сравнить распределения типов с исключением `Empty` (п.7.1).
3. Для Reasoning: доля дубликатов `text` внутри `step_attempt_id` (проверка §4.4).
4. Проверить, есть ли попытки с ассистентскими мыслями и нулём действий (объясняет часть gap, §4.2 п.4).

---

## Итоговое резюме

Проект параллельно ведёт три формализации одного объекта (`chain_attempt_id`): **действия+мысли**
(`taxonomy.py`), **структурный граф** (`graphectory_pipeline.py`), **CPA-эпизоды** (`cpa_full.py`).
Фаза 3 закрыла 6 блокеров baseline и синхронизировала граф с taxonomy по классификации мыслей
(импорт `_extract_text`/`_strip_service_text`/`classify_thought`), фикс 3.2b добавил порог
`len <= 5 → Empty`. Классификация на уровне одного `content` **идентична** в двух местах — это правильно
и подтверждается кодом. Однако **согласованы только сами функции классификации, а не отбор/дедуп/порог**:
они реализованы дважды и по-разному, что и даёт известный gap. CPA — автономный пилот с LLM-разметкой,
не связанный с признаками графа и дублирующий вспомогательные функции.

## Top-3 самых важных находок

1. **Порог «пусто/коротко» дублирован по-разному: `taxonomy.py:866` (`str.len() > 5`, RAW) vs
   `graphectory_pipeline.py:319` (`len(text.strip()) <= 5`).** Это реальный источник расхождения
   `Empty`/`Other` и того, что `thoughts_with_taxonomy.csv` содержит строки (в т.ч. `Empty`),
   которых нет в графе. → HIGH.

2. **Дедупликация мыслей — два разных ключа** (`taxonomy.py:856-858` — по `event_order` c приоритетом
   потока; `graphectory_pipeline.py:516` — по `(step, md5(content))`). Это главный механизм known gap
   (taxonomy сохраняет cross-stream дубликаты, граф их схлопывает) и наиболее вероятная причина
   «+490 Reasoning» в CSV taxonomy. → HIGH.

3. **`graphectory_pipeline.py:903-908` молча пропускает цепочку при исключении** (`[skip cid]` в stderr,
   строка в CSV не пишется). Скрытая потеря попыток/признаков: «4127 строк» = сколько записалось, а не
   сколько было входных. → HIGH.

---

*Отчёт подготовлен без изменений кода, без запуска пайплайнов и без доступа к БД. Коммит — за
пользователем.*








---

## Что исправлено по итогам ревизии

Дата исправлений: 2026-12-06 (pre-load hardening; код правился, артефакты НЕ перегенерировались, БД/`.env`
не читались). Ниже — только top-3 находки (§6 HIGH / Top-3 в конце отчёта); остальные разделы не менялись.

1. **Silent skip цепочки в графе (было: §6 HIGH, `graphectory_pipeline.py:903-908`).** Молчаливое
   `print("[skip {cid}]") + continue` заменено на запись причины в `data/processed/graph_skips.csv`
   (колонки `chain_attempt_id, error_type, error_message, occurred_at`; файл перезаписывается каждый
   прогон, при 0 пропусков — только заголовок) + финальная сводка
   `total_chains_in/written/skipped/skip_reasons(top-5)`. Пропущенные цепочки в `chain_features.csv` НЕ
   попадают (прежнее поведение), но теперь видны. Места: `SKIP_FIELDS`/`DEFAULT_SKIPS_OUT`
   (`:133-138`), `open_skips_writer` (`:812`), `--skips-out` (`:842`), запись (`:940-948`), сводка
   (`:971-979`).

2. **Двойной порог «пусто/коротко» (было: §4.1 / Top-3 #1, `taxonomy.py:866` vs
   `graphectory_pipeline.py:319`).** Одной функцией стал и порог длины, и проверка «служебности»:
   `_is_service_only` (`taxonomy.py:664`) + `is_meaningful_text` (`:706`); `_strip_service_text`
   (`:685`) теперь использует `_is_service_only` (поведение не изменилось). `taxonomy.py:957` →
   `df[df["text"].apply(is_meaningful_text)]`; `graphectory_pipeline.py:331` →
   `if not is_meaningful_text(text): return "Empty"`. Внутренняя защита `classify_thought` сохранена.

3. **Разные ключи дедупа мыслей (было: §4.2 / Top-3 #2, `taxonomy.py:856-858` vs
   `graphectory_pipeline.py:516`).** Единый хелпер `dedup_thoughts` (`taxonomy.py:742`, ключ
   `(chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content)))`, приоритет потока
   `native>tool_trace>bridge`, стабильная сортировка `prio→event_order→_ord`) + канонизация
   `canon_content_for_hash` (`:718`, `dict/list → json.dumps(sort_keys=True)`), делающая совместимыми
   jsonb-объект (taxonomy) и `content::text` (граф). Используется в `taxonomy.py:947` и в
   `graphectory_pipeline.py:521,523`. Ограничение (str канонизируется «как есть») задокументировано в
   docstring, а не «починено» молча.

> Замечание: эти три правки **меняют числа** (`n_*_thoughts`, число строк `thoughts_with_taxonomy.csv`) —
> артефакты `baseline_4b` (`features.parquet`, `reports/4b/`, `models/4b/`) несравнимы с новым прогоном;
> при перезагрузке данных их нужно переименовать в `*_baseline_4b` для сравнения (см. `STATE.md`).

