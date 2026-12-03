# STATE

## Фаза
2.2b — выполнение плана B (порт fuzzy-fallback + event_order/tools_inside, удаление CoALA legacy, удаление файлов B, доки)

## Статус
completed

## Что сделано
- **Порт fuzzy-fallback в `cpa_full.py`** (пункт 2): в `cmd_consolidate` добавлена опция `--fuzzy`
  (default off — поведение по умолчанию не менялось). Хелпер `fuzzy_match` = `difflib.get_close_matches`,
  `n=1`, `cutoff=0.4`; непокрытая метка при включённом `--fuzzy` дописывается алиасом в ближайшую
  каноническую функцию, иначе (как и раньше) становится singleton. Добавлен `import difflib`,
  упоминание в module docstring и `--help` команды `consolidate`.
- **Перенос `event_order_first`/`event_order_last`/`tools_inside` в `episodes.csv`** (пункт 3):
  в `cpa_full.episode_row` добавлены три колонки (минимальная правка, без рефакторинга): `event_order_first`
  = `acts[0]["event_order"]` (min), `event_order_last` = `acts[-1]["event_order"]` (max, список отсортирован
  по `event_order`), `tools_inside` = имена инструментов эпизода через `|`.
- **Удаление CoALA legacy + `--compare` из `src/agent_traces/taxonomy.py`** (пункт 1): удалены
  `ACTONOMY_TO_COALA`, `get_coala_legacy`, колонка `coala_legacy`, print-блок, diff-блок `--compare`,
  флаг `--compare` и его проброс; правлены docstring/help. `python -m py_compile` — OK.
- **Удалены 6 файлов** (пункт 4): `taxonomy.py` (root), `agent_research_pipeline.py`,
  `CPA/cpa.py`, `CPA/cpa_preparing_data.py`, `CPA/cpa_opeai.py`, `CPA/cpa_consolidate.py`.
  Перед удалением проверено: ни один `.py` не импортирует их (`grep` — чисто). `CPA/cpa_analysis.py` (D) не тронут.
- **Обновлены доки** (пункт 5): `src/agent_traces/README_taxonomy.md` (убраны `--compare`/`coala_legacy`),
  `src/agent_traces/README_cpa.md` (`cpa.py` → `cpa_full.py`, оставлен единственным; упомянуты `--fuzzy`
  и новые колонки эпизодов), `PROJECT_CONTEXT.md` (убраны `coala_legacy`/`--compare`, `cpa.py` → `cpa_full.py`),
  `README.md` (`cpa.py` → `cpa_full.py`).
- Коммит НЕ делался.

## Ключевые решения
- **Fuzzy-fallback сохранён как opt-in** (`consolidate --fuzzy`, default off): логика 1:1 из
  `CPA/cpa_consolidate.py:118,262-281`, включая `cutoff=0.4`; `canonical_labels` берётся один раз до цикла
  (как в оригинале); по умолчанию сохраняется прежнее поведение «singleton».
- **`event_order_first`/`event_order_last`/`tools_inside` — часть схемы `episodes.csv`**: значения из
  отсортированного набора действий эпизода (SQL уже упорядочивает по `event_order`), потребителей у
  полей пока нет — перенесены как информационные (как в `CPA/cpa.py:193-194,198`).
- **CoALA legacy + `--compare` удалены** связанным изменением; downstream их не использовал.
- `TaxonomyMapper`, `ACTONOMY_TO_COALA` и др. упоминания в `AUDIT_REPORT.md`/`MERGE_PLAN.md`/`AGENT_PROMT.md`
  оставлены как исторические (описывают состояние до очистки) — код не затронут.

## Открытые вопросы (нужен ответ пользователя)
- **C**: `codebook_v0.5.json`.
- **D** (отложены): `CPA/cpa_analysis.py`, `diag.py`, `src/agent_traces/experiments/00_explore.py`,
  `docs/table_relationships.txt`, `3_coursework.pdf`.
- Q4 (gap): отдельный источник мыслей для openclaw.
- `src/agent_traces/README_graphtectory.md:122` всё ещё упоминает `TaxonomyMapper`/`extract_traces.py`
  (файл не входил в перечень доков пункта 5) — решить, чистить ли отдельно.

## Что дальше (следующая фаза)
- **Фаза 3 — baseline** (новым чатом, после команды пользователя). В этом чате НЕ начинать.

## Артефакты
- AUDIT_REPORT.md — разделы 3–5 (карта, согласованность, диагностика Other).
- BASELINE_PLAN.md — план baseline (раздел 6).
- CLEANUP_PLAN.md — план очистки A/B/C/D (раздел 7).
- MERGE_PLAN.md — план слияния категории B (фаза 2.2a).
- STATE.md — этот файл.


