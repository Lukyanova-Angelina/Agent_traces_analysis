# MERGE_PLAN — фаза 2.2a (план слияния категории B; ничего не удалено и не изменено)

Дата: 2026-12-03. Статус фазы: план готов, ждём подтверждения на 2.2b.
Проверено на: `STATE.md`, `CLEANUP_PLAN.md` (кат. B), `AUDIT_REPORT.md` §3.3/§4;
`taxonomy.py` (root), `src/agent_traces/taxonomy.py`, `src/agent_traces/cpa_full.py`,
`CPA/cpa.py`, `CPA/cpa_preparing_data.py`, `CPA/cpa_opeai.py`, `CPA/cpa_consolidate.py`,
`agent_research_pipeline.py`, `src/agent_traces/graphectory_pipeline.py` (`tool_to_group`),
`SQL/new_categories_actions.sql`, `README_taxonomy.md`, `README_cpa.md`.

Ограничения фазы соблюдены: к БД не подключались, скрипты не запускали, файлы не меняли.
Все ссылки — `файл:строка`, проверены чтением, не «возможно/вероятно».

---

## 0. Разграничение «трёх словарей» — это разные оси, а не дубли

| Ось | Где | Гранулярность | Назначение |
|---|---|---|---|
| **Act-ONOMY** | `src/agent_traces/taxonomy.py`: `ACTION_TO_ACTONOMY:26`, `ACTION_TO_SUBACTION:113` | 10 категорий + sub-action | разметка действий (baseline) |
| **XEPV (поведенческая)** | `src/agent_traces/graphectory_pipeline.py`: `_X/_E/_P/_V_*:211-242`, `tool_to_group:245` | 5 групп X/E/P/V/other | признаки графа |
| **Tool-family** | SQL-view `SQL/new_categories_actions.sql:9-16` (`NEW_v_action_categories.action_category`) и дублирующий его `TaxonomyMapper` в `agent_research_pipeline.py:11` | 6 семейств (Code & OS / File System / Office MCP / Agent Meta / Web & Vision / Other) | «каким инструментарием» сделан вызов |

Вывод: расхождения, зафиксированные в `AUDIT_REPORT.md:77` (`message` → `Communication`/`E`;
`todo` → `Memory`/`P`; `question` → `Communication`/`X`), — **ожидаемы**, потому что оси разные.
Сводить их в один словарь не нужно и вредно. Уникален только `TaxonomyMapper` (семейства),
и он уже дословно продублирован в SQL-view.

---

## 1. Таблица слияния (по каждой паре)

| # | Что переносим | Откуда | Куда | Уникально? | Риск | Сложность |
|---|---|---|---|---|---|---|
| 1 | Разметка действий (legacy + новая) | `taxonomy.py` (root, 199 стр.) | `src/agent_traces/taxonomy.py` | **Нет.** Root — строгий подмножество src. Значения категорий отличаются только написанием: `"Execution"` vs `"Executing"` (`root:27,121` vs `src:40,311`), `"Reflection"` vs `"Reflecting"` (`root:96` vs `src:102,259`). Ключи `ACTION_TO_ACTONOMY` идентичны; у root есть только упрощённый `main()` (`root:156-197`), эквивалент `run_actions_pipeline` | низкий | низкая |
| 2 | Ничего (эпилог: root удаляется) | — | — | — | низкий | низкая |
| 3 | Extra-колонки эпизода `event_order_first`, `event_order_last`, `tools_inside` | `CPA/cpa.py:193,194,198` | `src/agent_traces/cpa_full.py:episode_row:161-171` | **Да** (в `cpa_full` их нет; в `cpa_episodes.csv` они есть — `head -1`). Потребителей нет (`grep` находит только определение) | низкий | низкая |
| 4 | Статистика `print` после extract (`CPA/cpa.py:269-295`) | `CPA/cpa.py:269-295` | `cpa_full.cmd_extract:174` | Частично (у `cpa_full` только строка `[done]`) | низкий | низкая |
| 5 | Стратификация выборки | `CPA/cpa_preparing_data.py:stratify:18` | `cpa_full.cmd_sample:203` | **Нет.** Логика эквивалентна; отличается только имена страт (`D_long_episodes/E_with_errors` vs `D_long/E_errors`) и способ seed (pandas `random_state` vs `random.Random`) | низкий | низкая |
| 6 | Поле `_prompt_hash` в записи proposal | `CPA/cpa_opeai.py:237` (`prompt_hash:151`) | `cpa_full.cmd_label:251` | **Да** (`cpa_proposals.jsonl` содержит `_prompt_hash`; в `cpa_full` — нет). Потребителей нет | низкий | низкая |
| 7 | Гранулярные статусы валидации | `CPA/cpa_opeai.py:validate_proposal:133` (`parse_error`, `missing_<k>`, `bad_label_format`) | `cpa_full.validate:233` (сейчас `missing_field`/`bad_label`/`error`) | **Да** (диагностика тоньше) | низкий | средняя |
| 8 | Развёрнутый `SYSTEM_PROMPT` с примерами | `CPA/cpa_opeai.py:26-69` | `cpa_full.LABEL_SYSTEM:35-46` | Частично (смысл тот же, у `cpa_full` короче; examples опущены) | низкий | низкая |
| 9 | Fuzzy-fallback непокрытых меток (`difflib.get_close_matches`) | `CPA/cpa_consolidate.py:118,262-281` | `cpa_full.cmd_consolidate:290` | **Да** (`cpa_full` убрал его намеренно, `:338-339` — есть только singleton-fallback) | средний | средняя |
| 10 | Поле `version` в кодбуке | `CPA/cpa_consolidate.py:47,253` (`"v0.5"→"v0.6"`) | `cpa_full.cmd_consolidate:348` (пишет `{"functions": ...}` без version) | **Да** (косметика) | низкий | низкая |
| 11 | Категории-семейства `TaxonomyMapper.map_to_category` | `agent_research_pipeline.py:11-30` | SQL-view `new_categories_actions.sql:9-16` (`NEW_v_action_categories`) | **Нет** (дословный дубль view) | низкий | низкая |
| 12 | Coarse-маппинг `TaxonomyMapper.map_to_coala` (`"Internal: Planning"`, `"External: Grounding/Tool Use"`, …) | `agent_research_pipeline.py:33-42` | — (никуда; аудитории нет) | **Да, но невостребован** (ни один пайплайн/артефакт его не потребляет) | низкий | низкая |
| 13 | Legacy-словарь `ACTONOMY_TO_COALA` + `get_coala_legacy` + колонка `coala_legacy` + `--compare` | `src/agent_traces/taxonomy.py:100-106,398-400,577,609-610,655-665,770-774` | — (удаление связанным изменением) | **Да** (только для диагностики legacy→new) | средний | средняя |

Пометки:
- Строки 3,4,6,7,9,10 — реально уникальная логика в `CPA/*`. Но всё это: либо информационные
  поля без потребителей (3,6), либо диагностика/косметика (4,7,10), либо **намеренно удалённая**
  автором `cpa_full` эвристика (9). См. §2 «CPA/*».
- Строка 1 — переносить нечего; root `taxonomy.py` удаляется после правки doc-ссылок по имени
  (`PROJECT_CONTEXT.md:16`, `README.md:24`) — сами ссылки, по `STATE.md:24`, указывают на модуль,
  а не на root-файл, поэтому удаление кода не ломает; правится только текст.

---

## 2. Решения по спорным пунктам

### 2.1. `TaxonomyMapper` — переносить в `tool_to_group` или оставить отдельным модулем?

**Решение: ни то, ни другое. Удалить вместе с `agent_research_pipeline.py`.**

Обоснование:
1. `TaxonomyMapper.map_to_category` (`agent_research_pipeline.py:11-30`) — это **tool-family**
   (6 семейств), а `tool_to_group` (`graphectory_pipeline.py:245`) — **поведенческая** ось
   (X/E/P/V, 5 групп). Семантика разная: `todo` → `Agent Meta` (family) и `P` (поведение);
   `exec` → `Code & OS` (family) и `E` (поведение). Перенос сломал бы признаки графа.
2. Категории `TaxonomyMapper` **дословно совпадают** с SQL-view `NEW_v_action_categories`
   (`new_categories_actions.sql:9-16`), который по `CLEANUP_PLAN.md:12` **сохраняется** и уже
   используется (`00_explore.py:30`). Значит, family-ось не теряется при удалении класса.
3. `map_to_coala` (`:33-42`) — своя coarse-схема ярлыков (`"Internal: Planning"` и т.п.),
   отличная и от legacy (`ACTONOMY_TO_COALA`), и от новой (`ACTONOMY_TO_coala`). Ни один
   артефакт её не читает (её единственный вызов — `agent_research_pipeline.py:66`, который сам
   сломан: `run_id` нет во `v_chain_attempts`). Ценности нет.
4. «Оставить отдельным модулем» — держать третий словарь ради одного нерабочего скрипта.
   Противоречит цели фазы.

Итог: удаляем `agent_research_pipeline.py` целиком (после подтверждения B). Если позже
понадобится программный маппер семейств — реализовать его **один раз** от SQL-view
`NEW_v_action_categories` (или тонкой функцией в `taxonomy.py`), а не как третий словарь.

### 2.2. CoALA legacy: удалять или оставлять для `--compare`? Что ломается?

**Факты:**
- `ACTONOMY_TO_COALA` (`src/agent_traces/taxonomy.py:100-106`) используется **только**
  `get_coala_legacy:398-400`, который вызывается **только** в `run_actions_pipeline:577`
  (колонка `coala_legacy`).
- Колонка `coala_legacy` используется **только** в печати `:609-610` и в блоке `--compare`
  (`:655-665`), который включается флагом `--compare` (`:770-774`).
- Новый словарь `ACTONOMY_TO_coala:253` (+ `SUBACTION_TO_coala:279`) используется `get_coala:425`
  → колонка `coala`. **Downstream-потребители читают `coala`, а не `coala_legacy`.**

**Что ломается при удалении legacy (если удалять «в лоб»):**
- `NameError: get_coala_legacy` (определение удалено, вызов на `:577` остался);
- затем `KeyError: 'coala_legacy'` в `:610` и в `compare`-блоке `:656`.

То есть удаление **связанное**: нельзя удалить только словарь. Нужно атомарно убрать
`ACTONOMY_TO_COALA` + `get_coala_legacy` + строку `coala_legacy` + print `:609-610` +
блок `--compare:655-665` + флаг `:770-774` + правки доков (`README_taxonomy.md:14,25,50`,
`PROJECT_CONTEXT.md:55`).

**Что реально теряется при удалении:** только диагностика diff `coala_legacy → coala`.
Она уже сыграла роль (расхождения зафиксированы в `README_taxonomy.md:67-68`); ни один
выходной артефакт/классификатор от неё не зависит.

**Решение: удалить legacy + `--compare` одним связанным изменением в 2.2b** (не в составе
удаления файлов, отдельным шагом, с проверкой `python -m py_compile`). Обоснование: два
почти одинаковых словаря — задокументированный footgun (`README_taxonomy.md:75`, риск №12);
ценность `--compare` исчерпана. Альтернатива (оставить) допустима, если пользователь хочет
сохранить диагностику — тогда ничего не трогаем и пункт закрывается как «решено: оставить».

### 2.3. `CPA/*`: какая логика теряется, если удалить? (`cpa_analysis.py` — категория D, не трогаем)

Уникальное в `CPA/*`, чего нет в `cpa_full.py` (см. таблицу §1, строки 3–10):
1. `cpa.py:193-194,198` — колонки эпизода `event_order_first`, `event_order_last`,
   `tools_inside`. **Потребителей нет** (grep: только определение). Информационные.
2. `cpa.py:269-295` — развёрнутая статистика после extract. Диагностика.
3. `cpa_opeai.py:237` — поле `_prompt_hash` в записи proposal. **Потребителей нет.**
4. `cpa_opeai.py:133-147` — тонкие статусы (`parse_error`, `missing_<field>`, `bad_label_format`)
   вместо `missing_field`/`bad_label`/`error`. Диагностика.
5. `cpa_opeai.py:26-69` vs `cpa_full.LABEL_SYSTEM` — развёрнутый промпт с примерами; смысл тот же.
6. `cpa_consolidate.py:118,262-281` — **fuzzy-fallback** (`difflib`) для непокрытых меток.
   `cpa_full` его **убрал намеренно** (`cpa_full.py:338-339`), заменив singleton-fallback.
7. `cpa_consolidate.py:47,253` — поле `version` в кодбуке (косметика).
8. `CPA/cpa_preparing_data.py` — эквивалент `cpa_full.cmd_sample` (потери нет).

**Вывод:** при удалении `CPA/*` теряется только диагностика/косметика, **не покрытие CPA-пайплайна**.
Единственный смысловой вопрос — fuzzy-fallback (п.6): это осознанное расхождение, а не пропуск.
Рекомендация: **ничего из `CPA/*` не переносить** — `cpa_full.py` уже канонический пайплайн
(подтверждено `README_cpa.md`, `AUDIT_REPORT.md:17,71`); опционально, если пользователь хочет
вернуть fuzzy — добавить его в `cpa_full.py:cmd_consolidate` отдельным маленьким патчем.
`CPA/cpa_analysis.py` (D) не трогаем.

---

## 3. Предлагаемый порядок 2.2b (по согласованию; ничего не делаем сейчас)

1. **Правки doc-ссылок по имени** (текст): `PROJECT_CONTEXT.md:16`, `README.md:24` — уточнить,
   что речь о модуле `src/agent_traces/taxonomy.py` (без изменения кода).
2. **Связанное изменение CoALA** (§2.2): убрать legacy-словарь + `get_coala_legacy` +
   `coala_legacy` + `--compare` + доки; `python -m py_compile src/agent_traces/taxonomy.py`.
3. **Удаление файлов B** (после страховочного тега, он уже есть —
   `backup/pre-cleanup-20261203`): `taxonomy.py` (root), `agent_research_pipeline.py`,
   `CPA/cpa.py`, `CPA/cpa_preparing_data.py`, `CPA/cpa_opeai.py`, `CPA/cpa_consolidate.py`.
   `CPA/cpa_analysis.py` (D) и `SQL/new_categories_actions.sql` — **не** удалять.
4. **Опционально** — патч fuzzy-fallback в `cpa_full.py` (§2.3), если пользователь решит вернуть.
5. Без `git commit`. Отчёт: `git diff --stat` + grep на битые ссылки.

Проверка после правок (без БД): `python -m py_compile src/agent_traces/taxonomy.py
src/agent_traces/cpa_full.py`; grep `get_coala_legacy|coala_legacy|--compare` — не должно
остаться «висячих» вхождений в коде; grep `TaxonomyMapper|import cpa|cpa_preparing_data`.

---

## 4. Ссылки

- `CLEANUP_PLAN.md` — таблица A/B/C/D (пункты 6–10 = B).
- `AUDIT_REPORT.md` — §3.2 (дубли), §3.3 (док-расхождения), §4.1 п.14 (два CoALA), §4.3.
- `STATE.md` — статус фазы 2.2a.
