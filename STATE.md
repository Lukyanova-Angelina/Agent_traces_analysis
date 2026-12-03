# STATE

## Фаза
3.1b — финальный фикс Empty-токенов (служебные NO_REPLY / MEDIA:* / битые <unk>, <|...|> → Empty; отказы модели остаются Other)

## Статус
completed

## Что сделано
### Фаза 3.1b (Empty-токены) — 2026-12-03
- **Решение по остаткам `Other`** (из отчёта 3.1): `NO_REPLY` → `Empty`; `MEDIA:*` → `Empty`;
  битые `<unk>` / `<|...|>` → `Empty`. Тексты-отказы модели («I cannot help», «don't have access»,
  «I can't assist») **оставлены `Other`** (реальные мысли вне таксономии, новую категорию не вводим).
- **`taxonomy.py`** — новая функция `_strip_service_text` (сразу после `_extract_text`) и её вызов
  в `run_thoughts_pipeline` сразу после `_extract_text`, **перед** `classify_thought`:
  одиночный `NO_REPLY` (в т.ч. `NO_REPLY\n`) → `""`; строка только из `MEDIA:<файл>` → `""`;
  строка только из `<unk>`/`<|...|>` → `""`; иначе текст возвращается без изменений.
- Проверка: `python -m py_compile src/agent_traces/taxonomy.py` → **OK**. Скрипты/пайплайн/БД
  не запускались, коммит не делался.
- **Оценка in-memory** по текущему `thoughts_with_taxonomy.csv` (импорт `_strip_service_text` и
  `classify_thought` из модуля, БЕЗ БД): **272 строки** переходят `Other → Empty` —
  `NO_REPLY` **249** (openclaw), `MEDIA:*.docx/.xlsx` **14** (openclaw), битые `<unk>` **9**
  (openclaw 8, hermes 1); всего **13 уникальных текстов**. Тексты-отказы не затронуты: 0 из
  совпавших под regex отказов опустели.
- **Важно:** пайплайн отсекает `text.len() <= 5` **до** классификации, поэтому `""`-строки
  фактически **исключаются** из `thoughts_with_taxonomy.csv` (в классификаторе это `Empty`),
  как и `tool_use`-only в фазе 3.

### Фаза 3.1 (багфикс мыслей) — комментарии ниже относятся к фазе 3, оставлены как контекст
- **Баг 1 — склейка блоков.** Проверено по коду и данным: `"".join(parts)` в `_extract_text` уже
  НЕ было, стояло `"\n".join(parts)`; строк «createdwith»/«xlsxcreated» нет ни в
  `thoughts_with_taxonomy.csv`, ни в `.before.csv` (`grep` = 0). Но диагностировано **234 строки, где
  `\n` попадает ВНУТРЬ предложения** (opencode 102, openclaw 126) — именно это при схлопывании
  переводов строк снаружи даёт «createdwith». Поэтому добавлен `_join_parts` (taxonomy.py):
  блок после конца предложения (`. ! ? : ; … ) ]` кавычки) или блок-элемент списка (`- `/`* `/`1. `)
  → с новой строки; блок внутри предложения → через **пробел**; пустой блок → разделитель абзаца.
  Одиночный блок — как раньше. Прогнано 5 кейсов из реальных текстов (в т.ч. точные цитаты из
  задания) — «createdwith» = 0, `_extract_text` на блоках даёт «has been created with the merged data.».
- **Баг 2 — новые типы мыслей.** В `THOUGHT_PATTERNS` добавлены **Verification** (10 паттернов с `\b`:
  `checks?/tests? (pass|failed)`, `all (checks|tests) …`, `(passed|failed) (the )?(checks?|tests?|validation|requirements)`,
  `validation (passed|failed|passes|fails)`, `\bverif\w+`, `\bvalidat\w+`, `requirements … met`, ru `провер/валидац`)
  и **Completion** (9 паттернов: `has been (created|saved|written|updated|generated|stored|exported)`,
  `(created|saved|written|updated|generated|exported) successfully`, `successfully (…)`,
  `file (created|saved|written|generated)`, `created (with|the file|as requested)`, `written to`,
  `(task|work|job) … (completed|complete|done|finished)`, `\b(completed|finished|done)\b`, ru `создан/сохранён/завершен/выполнен/готово/успешно`).
  Приоритет при равенстве score: **Reflecting > Planning > Reasoning > Verification > Completion**
  (`priority` = 5/4/3/2/1/0), т.е. Verification важнее Completion.
- **README_taxonomy.md** — новый п/п 2.1 (склейка блоков, таблица паттернов Verification/Completion,
  примеры отнесения), список типов в разделе 2 и строка приоритета обновлены; в списке рисков п.10
  (`confidence` для `Other`) приведён к фиксу фазы 3 (`0.0`).
- **Проверка без прогона (по заданию).** `py_compile src/agent_traces/taxonomy.py` → **OK**.
  Сэмпл 50 строк (25 opencode + 25 openclaw) → `/tmp/sample.txt` (вне репо, через pandas). Оценка
  in-memory по текущему CSV (импорт `classify_thought` из модуля, БЕЗ пайплайна и БД): доля `Other`
  opencode **65.9% → 16.7%**, openclaw **50.1% → 22.7%**, hermes **44.8% → 15.2%**; из 4293
  opencode-Other → Completion 2327, Verification 879, осталось Other 1087. 677 строк не-`Other`
  сменили тип на Completion/Verification — это снятие ложных Planning/Reasoning/Reflecting
  (напр. «…created successfully. The first few rows…» был Planning по слову «first»).
- Ограничения соблюдены: **НЕ коммитил**, скрипты/пайплайны не запускал; запрос к БД (MCP) был
  отклонён пользователем → анализ только по CSV.

- **`taxonomy.py`** — 6 правок фазы 3:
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
- **Фаза 3.1b: служебные токены → `Empty`, отказы → `Other`.** `NO_REPLY` / `MEDIA:*` / `<unk>` /
  `<|...|>` — это не мысли модели (маркер отсутствия ответа, вложения, битые токены) →
  `_strip_service_text` возвращает `""` (→ `Empty`). Тексты-отказы («I cannot help…») — реальные
  мысли вне таксономии, их НЕ трогаем, остаются `Other`.
- **Фаза 3.1: склейка блоков — «умная» (`_join_parts`), а не `" ".join`.** Чистый `"\n".join`
  ломает предложение на границе блоков (234 строки), чистый `" ".join` уничтожает структуру
  списков/абзацев (3728 многострочных строк, из них большинство — планы и блоки проверок).
  Поэтому: конец предложения / элемент списка → `\n`, середина предложения → пробел.
- **Фаза 3.1: `Completion`/`Verification` — отдельные типы, а не расширение `Reasoning`.**
  Новые открытые вопросы (см. ниже): `NO_REPLY`, `MEDIA:*`, отказы модели остаются в `Other`.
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
- ~~**Фаза 3.1:** что делать с `NO_REPLY` (249 строк) / `MEDIA:*.xlsx` / `<unk>…`~~ — **закрыто в
  фазе 3.1b**: служебные токены → `Empty` (`_strip_service_text`).
- **Фаза 3.1b (решение принято):** тексты-отказы модели («I cannot help», «don't have access»,
  «I can't assist») **остаются `Other`** — это реальные мысли вне таксономии; новую категорию
  не вводим.
- **C**: `codebook_v0.5.json`.
- **D** (отложены): `CPA/cpa_analysis.py`, `diag.py`, `src/agent_traces/experiments/00_explore.py`,
  `docs/table_relationships.txt`, `3_coursework.pdf`.
- Q4 (gap): отдельный источник мыслей для openclaw (фикс tool_use-only закрыл ~90%, но не всё).
- ~~`00_explore.py:19` содержит `is_canary IS FALSE`~~ — **закрыто в финале фазы 3** (убран).
- ~~`README_graphtectory.md:35` описывает `is_canary = false` / `--include-canary`~~ — **закрыто в финале
  фазы 3** (обновлено).
- Колонка-ковариата `is_canary` в `chain_features.csv` пока не добавлена — шаг фазы 4.

## Что дальше (следующая фаза)
- **Повторный прогон мыслей — пользователем** (новым чатом, после его команды):
  `python taxonomy.py --mode thoughts` по `EXTRACTION_INSTRUCTIONS.md` → новый
  `thoughts_with_taxonomy.csv` с типами `Completion`/`Verification`, переклеенными текстами
  и отсечёнными служебными токенами (`NO_REPLY`/`MEDIA:`/`<unk>` → `Empty`, ожидаемо −272 строки
  из `Other`); затем анализ `Other` «до/после» и сверка с оценками (opencode Other ≈ 17%).
- После прогона — **фаза 4**: сборка/запуск baseline из `BASELINE_PLAN.md`. В этом чате не начинать.

## Артефакты
- AUDIT_REPORT.md — разделы 3–5 (карта, согласованность, диагностика Other).
- BASELINE_PLAN.md — план baseline (раздел 6).
- CLEANUP_PLAN.md — план очистки A/B/C/D (раздел 7).
- MERGE_PLAN.md — план слияния категории B (фаза 2.2a).
- EXTRACTION_INSTRUCTIONS.md — как прогнать экстракцию после фиксов фазы 3.
- STATE.md — этот файл.


