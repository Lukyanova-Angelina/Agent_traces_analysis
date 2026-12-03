# STATE

## Фаза
3.2 — синхронизация графа с новой таксономией мыслей (единый источник taxonomy.py; 6 типов + Empty)

## Статус
completed

## Что сделано
### Фаза 3.2 (граф ↔ таксономия мыслей) — 2026-12-04
- **Единый источник истины.** `graphectory_pipeline.py` импортирует из `taxonomy.py`
  `_extract_text`, `_strip_service_text`, `classify_thought` (через
  `sys.path.insert(0, str(Path(__file__).resolve().parent))`, `# noqa: E402`). Свои
  `_PLANNING_KW`/`_REFLEXIVE_KW`/`_content_to_text`/локальный `classify_thought` удалены; вместо них
  `_thought_type_of(content_json)` = `classify_thought(_strip_service_text(_extract_text(content_json)))["thought_type"]`.
- **Новые признаки графа** (в `FIELDS` и `extract_metrics`, хелпер `_frac_thoughts`):
  `n_reasoning_thoughts`, `n_verification_thoughts`, `n_completion_thoughts` (+ доли
  `frac_reasoning_thoughts`, `frac_verification_thoughts`, `frac_completion_thoughts`).
  Существующие `n_planning_thoughts`, `n_reflexive_thoughts` (`Reflecting`), `n_other_thoughts`,
  `frac_planning_thoughts` оставлены.
- **Служебные токены.** При извлечении текста в графе (`content → text`) применяется
  `_strip_service_text`: `NO_REPLY`/`MEDIA:*`/`<unk>`/`<|...|>` → `Empty`, `tool_use`-only → `Empty`;
  `Empty` мыслью не считается и не входит ни в один счётчик (доли считаются от `n_assistant_messages`).
- **Проверка in-memory (без БД).** По `thoughts_with_taxonomy.csv` (12436 строк): попытка opencode
  `5b3e8cec-59c0-5f83-a09f-43e7c86df5f5` (Completion=5, Verification=2 после дедупа) → граф
  `n_completion_thoughts=5`, `n_verification_thoughts=2`, совпадает с CSV после дедупа по
  `(step_attempt_id, content)`. `n_completion_thoughts > 0` — OK.
- `python -m py_compile src/agent_traces/graphectory_pipeline.py` → **OK**; обе формы запуска
  (`python src/agent_traces/graphectory_pipeline.py --help` и из каталога модуля) — EXIT=0.
  БД/полный прогон не запускались, коммита нет.
- **README_graphtectory.md** — раздел «Мысли ассистента» переписан (новые категории, единый источник
  `taxonomy.py`, `Empty`-токены, доли от `n_assistant_messages`); ограничение №5 обновлено.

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
- **Фаза 3.2: граф и таксономия — один источник (`taxonomy.py`).** Дублирующие ключевые слова
  мыслей в `graphectory_pipeline.py` удалены; тип мысли считается импортированными
  `_extract_text`/`_strip_service_text`/`classify_thought`, поэтому `n_*_thoughts` в графе
  согласованы с `thoughts_with_taxonomy.csv`. `frac_*_thoughts` — от `n_assistant_messages`
  (та же база, что у `frac_planning_thoughts`); `Empty` никуда не входит.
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
- **Пользователь перезапускает graphectory** (новым чатом, после его команды):
  1. `python src/agent_traces/graphectory_pipeline.py --dry-run` (сколько попыток будет обработано),
  2. `python src/agent_traces/graphectory_pipeline.py --limit 20` (проверка признаков мыслей),
  3. полный прогон → новый `chain_features.csv` с `n_reasoning/verification/completion_thoughts`.
  Ожидаемо: `n_completion_thoughts`/`n_verification_thoughts` > 0 (раньше Completion=3678 /
  Verification=1974 из CSV уходили в `n_other_thoughts`).
- После прогона — **фаза 4**: сборка/запуск baseline из `BASELINE_PLAN.md`
  (в т.ч. добавить колонку-ковариату `is_canary`). В этом чате не начинать.

## Артефакты
- AUDIT_REPORT.md — разделы 3–5 (карта, согласованность, диагностика Other).
- BASELINE_PLAN.md — план baseline (раздел 6).
- CLEANUP_PLAN.md — план очистки A/B/C/D (раздел 7).
- MERGE_PLAN.md — план слияния категории B (фаза 2.2a).
- EXTRACTION_INSTRUCTIONS.md — как прогнать экстракцию после фиксов фазы 3.
- STATE.md — этот файл.


