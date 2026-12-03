# STATE

## Фаза
3 — фикс блокеров baseline (valid_for_scoring, content-блоки/tool_use→Empty, arguments-fallback, `\b`, ORDER BY, confidence Other)

## Статус
completed

## Что сделано
- **`taxonomy.py`** — 6 правок:
  фильтр `valid_for_scoring IS TRUE` в SQL действий и мыслей (через `JOIN v_chain_attempts`, т.к.
  в trace-views этой колонки нет); `trace_stream_id` в `ORDER BY` действий (2-м, перед `event_order`);
  `_extract_text` переписан под блоки — только текстовые блоки, `tool_use`-only/не-текстовый content → `""`
  (→ Empty, не Other); fallback аргументов `command`/`cmd`/`script` (`get_command`); `\b`-regex по командам
  чтения (`_SHELL_READ_RE`) вместо `"ls "`/`"cat "`; `confidence` для `Other` = `0.0` (было 0.3).
- **`graphectory_pipeline.py`** — `CHAIN_SQL`: убран фильтр `is_canary = :include_canary`, добавлен
  `valid_for_scoring IS TRUE`; удалён флаг `--include-canary` и `params`; `_get_command` + fallback в
  `extract_object`; `tool_to_group(t, command)`: shell+команда чтения (`ls/cat/...`) → `X`; команды
  прокинуты в `xepv_sequence_features` и групповые доли.
- **`cpa_full.py`** — `_get_command` + fallback `command`/`cmd`/`script` в `extract_object`; в `cmd_extract`
  отмечено, что фильтр `valid_for_scoring` приходит через входной CSV (в `v_chain_attempts` не ходим).
- Создан **`EXTRACTION_INSTRUCTIONS.md`** — проверка схемы SQL, команды запуска, ожидаемый output,
  процедура «Other до/после», предупреждения.
- **Финал фазы 3 (2 мелочи закрыты):**
  `experiments/00_explore.py:19` — убран `AND is_canary IS FALSE` (фильтр только `valid_for_scoring IS TRUE`);
  `README_graphtectory.md:33,35` — убраны `--include-canary` и `is_canary = false`, заменено на
  «канарейки входят в выборку, фильтр только `valid_for_scoring IS TRUE`».
- Проверено: `is_canary IS FALSE` больше нет ни в одном файле (`grep`); `--include-canary` /
  `is_canary = false` в README отсутствуют.
- `python -m py_compile` по всем трём файлам + `experiments/00_explore.py` — **OK**. Коммит НЕ делался.

## Ключевые решения
- **`valid_for_scoring` фильтруется через `JOIN v_chain_attempts`**: в trace-views (`v_agent_trace_actions`,
  `v_agent_trace_full`) этой колонки нет — только во `v_chain_attempts` (словарь: стр. 826). JOIN 1:1 по
  попытке, без размножения строк.
- **`is_canary` НЕ фильтруется**: канарейки равномерны по харнесам и идут ковариатой. В `graphectory`
  удалён флаг `--include-canary` (он по умолчанию их исключал) — теперь канарейки всегда в выборке.
- **`Other` → `confidence = 0.0`** (было 0.3). Варианты: 0.0 / NULL / оставить 0.3 → выбран **0.0**:
  `Other` = «ничего не сматчилось», это не вероятность; 0.0 согласовано с `Empty` и не создаёт вымысла.
- **tool_use-only / не-текстовый `content` → `""`** (→ Empty): убирает ~90% ложных `Other` (замер фазы 1).
  Строка-JSON разбирается как блоки, если это валидный JSON; иначе остаётся обычным текстом.
- **cpa_full фильтрует через входной CSV** (`chain_features.csv` от graphectory), а не JOIN'ом к
  `chain_attempts` — как и предписывал план.
- `trace_stream_id` в `ORDER BY` действий добавлен 2-м ключом (буквально по формулировке плана;
  `step_attempt_id` и `event_order` сохранены следом).

## Открытые вопросы (нужен ответ пользователя)
- **C**: `codebook_v0.5.json`.
- **D** (отложены): `CPA/cpa_analysis.py`, `diag.py`, `src/agent_traces/experiments/00_explore.py`,
  `docs/table_relationships.txt`, `3_coursework.pdf`.
- Q4 (gap): отдельный источник мыслей для openclaw (фикс tool_use-only закрыл ~90%, но не всё).
- ~~`00_explore.py:19` содержит `is_canary IS FALSE`~~ — **закрыто в финале фазы 3** (убран).
- ~~`README_graphtectory.md:35` описывает `is_canary = false` / `--include-canary`~~ — **закрыто в финале
  фазы 3** (обновлено).
- Колонка-ковариата `is_canary` в `chain_features.csv` пока не добавлена — шаг фазы 4.

## Что дальше (следующая фаза)
- **Фаза 4 — запуск экстракции пользователем + анализ baseline** (новым чатом, после команды пользователя).
  В этом чате НЕ начинать: пользователь сам прогонит `taxonomy.py`/`graphectory_pipeline.py` по
  `EXTRACTION_INSTRUCTIONS.md`, затем — анализ `Other` «до/после» и сборка baseline из `BASELINE_PLAN.md`.

## Артефакты
- AUDIT_REPORT.md — разделы 3–5 (карта, согласованность, диагностика Other).
- BASELINE_PLAN.md — план baseline (раздел 6).
- CLEANUP_PLAN.md — план очистки A/B/C/D (раздел 7).
- MERGE_PLAN.md — план слияния категории B (фаза 2.2a).
- EXTRACTION_INSTRUCTIONS.md — как прогнать экстракцию после фиксов фазы 3.
- STATE.md — этот файл.


