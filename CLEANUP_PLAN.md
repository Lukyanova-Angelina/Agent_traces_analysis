# CLEANUP_PLAN — фаза 1 (план очистки; ничего не удалено)

Раздел 7 отчёта фазы 1. Учтено финальное решение Q5.
Категории: **A** мёртвый, **B** дубль, **C** устаревший, **D** спорный. «Кто ссылается» — grep по проекту (без `.venv`).

## Решение Q5 (итог)

- **A (пп.1–5)** — удалять можно в фазе 2.
- **B (пп.6–10, 17)** — удалять можно в фазе 2, но только после слияния недостающих кусков.
- **C (п.11, `codebook_v0.5.json`)** — НЕ удалять в фазе 2; отдельным решением позже.
- **D (пп.12–16)** — не удалять; обсудить отдельно.
- `SQL/new_categories_actions.sql` — **НЕ удалять** (создаёт `NEW_v_action_categories`).
- При удалении root `taxonomy.py` — сначала поправить ссылки по имени `taxonomy.py` в `PROJECT_CONTEXT.md:16` и `README.md:24`.

## Таблица

| # | Файл / фрагмент | Что делает | Почему кандидат | Кто ссылается (grep) | Риск | Уверен. | Кат. | Фаза 2 |
|---|---|---|---|---|---|---|---|---|
| 1 | `extract_traces.py` (root) | Извлекает события/действия в CSV для ML | Помечен как неиспользуемый в docs; никем не импортируется | `README_graphtectory.md:122`, `PROJECT_CONTEXT.md:118` | низкий | высокая | A | удалить |
| 2 | `agent_research_pipeline.py` (root) | TaxonomyMapper + сбор фич | Не упоминается; сломан (`run_id` нет во `v_chain_attempts`) | нет | низкий | высокая | A | удалить |
| 3 | `src/agent_traces/config.py` | — | 0 байт (пустой) | нет | низкий | высокая | A | удалить |
| 4 | `src/agent_traces/data/loader.py` | — | 0 байт (пустой) | нет | низкий | высокая | A | удалить |
| 5 | `SELECT.sql`, `SELECT table_schema, table_name, table_t.sql`, `SQL/roles.sql`, `SQL/tasksa_types.sql`, `SQL/types_of_tasks.sql` (пустой), `SQL/01_exploration.sql` | черновые запросы | разрозненны | нет | низкий | средняя | A | удалить |
| 6 | `taxonomy.py` (root) | старая таксономия действий | Дубль `src/agent_traces/taxonomy.py` | `PROJECT_CONTEXT.md:16`, `README.md:24` (по имени) | средний | высокая | B | после слияния в src + правки ссылок |
| 7 | `CPA/cpa.py`, `CPA/cpa_preparing_data.py`, `CPA/cpa_opeai.py`, `CPA/cpa_consolidate.py` | разбитый CPA-пайплайн | Дубль `src/agent_traces/cpa_full.py` | `CPA/cpa.py:61`, `README_cpa.md` | средний | средняя | B | после слияния в cpa_full.py |
| 8 | Три словаря категорий инструментов (внутри файлов) | разметка инструментов | `ACTION_TO_ACTONOMY` vs `tool_to_group` vs `TaxonomyMapper`/`NEW_v_action_categories` не синхронны | внутри файлов, SQL-view | средний | средняя | B | слить в один источник |
| 9 | `ACTONOMY_TO_COALA` (legacy) внутри `src/agent_traces/taxonomy.py:100` | legacy-маппинг для `--compare` | Дубль `ACTONOMY_TO_coala:253` | используется `get_coala_legacy` (`:398`) | низкий | средняя | B/D | слить/проверить нужность `--compare` |
| 10 | `chain_featuress.csv`, `chain_features_v4.csv` (root) | старые граф-выходы | дубль `chain_features_full.csv` | нет (артефакты) | низкий | средняя | B | удалить |
| 11 | `codebook_v0.5.json` | старый кодбук | вытеснен `codebook_v0.6.json` | `cpa_consolidate.py:16`, `cpa_full.py` дефолт 0.6 | низкий | средняя | C | НЕ трогать в фазе 2 |
| 12 | `CPA/cpa_analysis.py` | анализ `cpa_proposals*.jsonl` | в `cpa_full.py` только `report`; группировка по первому слову уникальна | `CPA/` | низкий | средняя | D | отложено |
| 13 | `diag.py` (root) | анализ CSV-выходов | полезен; в `.gitignore` (`*diag.py`) | `graphectory_pipeline.py:198` (комментарий) | низкий | низкая | D | отложено (оставить) |
| 14 | `src/agent_traces/experiments/00_explore.py` | разведка БД | полезен | нет | низкий | низкая | D | отложено |
| 15 | `docs/table_relationships.txt` | ER-описание | полезно; часть «[ПРЕДПОЛОЖЕНИЕ]/[НЕ ПРОВЕРЕНО]» | значит. ценность | — | — | D | отложено |
| 16 | `src/agent_traces/3_coursework.pdf` | вложенный PDF | не код; обсудить | нет | — | — | D | отложено |
| 17 | Фрагменты внутри `graphectory_pipeline.py:56,73,75` | строки-заглушки в `FIELDS` | мёртвые комментарии | — | низкий | высокая | B (внутрифайлово) | удалить строки-заглушки |

## Порядок фазы 2 (когда будет отдельное «да»)

1. Пользователь подтверждает A+B (C — отдельным «да»); D отложено.
2. Пользователь создаёт страховочный тег. Команда (выполняет пользователь):
   ```bash
   git tag backup/pre-cleanup-YYYYMMDD
   ```
3. Удаляются только подтверждённые файлы, без попутных правок.
4. Коммит НЕ делается; отчёт: что удалено, что осталось в C/D, `git diff --stat`, grep на битые ссылки.

## Замечания

- Перед удалением root `taxonomy.py` обновить ссылки по имени в `PROJECT_CONTEXT.md:16` и `README.md:24`.
- `SQL/new_categories_actions.sql` сохранить.
