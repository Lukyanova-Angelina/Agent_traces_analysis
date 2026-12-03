# taxonomy.py

Гибридная таксономия для трейсов LLM-агентов: размечает **действия** и **мысли** по сохранённым попыткам цепочек в базе ATA.

## Что размечает

### 1. Действия (`v_agent_trace_actions`)

Каждый вызов инструмента (`action` + `arguments`) получает три уровня разметки:

| Колонка | Что это | Источник |
|---|---|---|
| `actonomy_legacy` | 10 категорий Act-ONOMY v1 (Retrieval / Grounding / Executing / ...) | `ACTION_TO_ACTONOMY` + refine по аргументам |
| `actonomy` | Act-ONOMY-совместимая (Executing / Reflecting / ...) | `ACTION_TO_SUBACTION` + refine по аргументам |
| `subaction` | sub-action Act-ONOMY (`from_local_corpus`, `executing_plan`, `with_users`, ...) | то же |
| `coala` | CoALA v2: Memory → Internal, Retrieval → External, точечные override | `ACTONOMY_TO_coala` + `SUBACTION_TO_coala` |

«Обманчивые» инструменты уточняются по аргументам:
- `bash` / `exec` / `terminal`: `pip install` → Grounding, `cat`/`grep` → Retrieval, `pytest`/`--debug` → `executing_debug`, иначе `executing_plan`.
- `browser`: всегда Grounding (навигация = взаимодействие).
- `read` с полем `command`: трактуется как shell → Executing.
- `office_officecli`: `query`/`get` → Retrieval, иначе Grounding.

Результат: **`actions_with_taxonomy.csv`** + распределения + проверки консистентности (Communication должна уйти в Grounding, CoALA для Memory/from_open_web/from_relevant_context/from_skill_library/terminating).

### 2. Мысли (`v_agent_trace_full`, `role='assistant'`)

Из jsonb-поля `content` извлекается текст, затем rule-based по regex-паттернам относится к одному из:

- **Reflecting** — «previous attempt failed», «realized», «mistake»
- **Planning** — «first / next / then», «I'll», «plan:»
- **Reasoning** — «because», «therefore», «this means»
- **Verification** — «checks pass», «tests failed», «verified», «validated», «all requirements met», «validation passed»
- **Completion** — «has been created», «created successfully», «has been saved», «written successfully», «has been updated», «task complete», «done», «has been generated», «successfully created»
- **Other / Empty** — ничего не сработало / пусто

При равенстве score приоритет: Reflecting > Planning > Reasoning > Verification > Completion (рефлексия важнее для анализа поведения, но Verification важнее Completion). Сохраняются `thought_type`, `matched` (сработавшие паттерны), `confidence` (доля совпадений лучшего типа), `first_sentence`.

#### 2.1. Границы блоков, Completion и Verification (фаза 3.1)

**Склейка блоков без потери слов.** `_extract_text` собирает текст через `_join_parts`:
блок после конца предложения (`.`, `!`, `?`, `:`, `;`, `…`, `)`, `]`, кавычки) → перевод
строки (сохраняет списки и абзацы: `All checks pass:\n- ...`); блок внутри предложения →
пробел. Это убирает артефакты «created» + «with» → «createdwith», «xlsx» + «created» →
«xlsxcreated», которые получались при склейке соседних text-блоков без разделителя.

**Зачем новые типы.** После фикса фазы 3 (берутся только текстовые блоки, без JSON-дампа)
доля `Other` у opencode выросла с 0.1% до 66%: реальные тексты opencode — короткие отчёты
о завершении («File restructured.xlsx created successfully.»), которые не ловились
паттернами Reasoning/Planning. Прежние «Reasoning» были артефактом старого парсера
(`json.dumps` ловил «because/first» в служебных полях JSON). Новые категории:

| Тип | Примеры паттернов (regex, `\b`, английские + пара русских) |
|---|---|
| Verification | `\bchecks? (pass\|passed\|fail\|failed)\b`, `\btests? (pass\|passed\|fail\|failed)\b`, `\ball (checks\|tests) (pass\|passed\|fail\|failed)\b`, `\b(passed\|failed) (the )?(checks?\|tests?\|validation\|requirements)\b`, `\bvalidation (passed\|failed\|passes\|fails)\b`, `\bverif\w+\b`, `\bvalidat\w+\b`, `\ball requirements (are )?met\b`, `\brequirements (are )?met\b`, `\b(провер\w+\|валидац\w+)\b` |
| Completion | `\bhas been (created\|saved\|written\|updated\|generated\|stored\|exported)\b`, `\b(created\|saved\|written\|updated\|generated\|exported) successfully\b`, `\bsuccessfully (created\|saved\|written\|updated\|generated\|exported)\b`, `\bfile (created\|saved\|written\|generated)\b`, `\bcreated (with\|the file\|as requested)\b`, `\bwritten to\b`, `\b(task\|work\|job)\s+(is\s+)?(completed\|complete\|done\|finished)\b`, `\b(completed\|finished\|done)\b`, `\b(создан\w*\|сохранён\w*\|завершен\w*\|выполнен\w*\|готово\|успешно)\b` |

Примеры отнесения (по текущему `thoughts_with_taxonomy.csv`):
- «File restructured.xlsx created successfully.» → **Completion**;
- «The file `reference_check.xlsx` has been created successfully.» → **Completion**;
- «All checks pass: - Source section: 40 words ...» → **Verification**;
- «Now verifying the output against the contract:» (openclaw) → **Verification**.

Дедупликация по `(chain_attempt_id, step_attempt_id, event_order)` с приоритетом `stream_kind`: native > tool_trace > bridge (разные потоки могут дублировать одну историю).

Результат: **`thoughts_with_taxonomy.csv`** + распределение типов по harness и средняя confidence.

## Запуск

```bash
export ATA_DB_URL="postgresql://user:pass@host/db"   # или в .env

python taxonomy.py --mode actions             # только действия
python taxonomy.py --mode thoughts            # только мысли
python taxonomy.py --mode both                # оба (по умолчанию)






## Таксономия: потенциальные риски и ошибки

### Критичные (влияют на результаты)
1. **Дубли потоков в действиях.** `run_actions_pipeline` не фильтрует `stream_kind`. Один вызов может попасть в native, tool_trace и bridge, и счётчики окажутся завышены. Нужен фильтр `stream_kind = 'native'`.
2. **Невалидные попытки не отсеиваются.** Фильтр по `chain_attempts.valid_for_scoring IS TRUE` отсутствует. `NULL` тоже не равен `true`.
3. **Дедупликация мыслей может терять события.** Ключ `(chain_attempt_id, step_attempt_id, event_order, role)` не содержит `trace_stream_id`, а `event_order` задан внутри потока. Разные события из разных потоков с одинаковым `event_order` схлопнутся.
4. **Regex для мыслей рассчитаны на английский.** Если ответы моделей на русском, большинство уйдёт в `Other`. Это ложный результат, а не признак отсутствия рефлексии.
5. **Ключи аргументов различаются по моделям.** Код читает только `command`. Для других моделей команда может лежать в `cmd`, `script` или в строке JSON. Такие действия молча попадут в `Executing` или `Other`.

### Методологические
6. **Подстрочные совпадения в правилах по командам.** `"cat "` срабатывает на `concat `, `"ls "` на `tools `, `"find "` на `refind `. Нужны границы слов.
7. **Расхождение legacy и новой разметки.** `browser` в legacy с `goto` даёт `Retrieval`, в новой всегда `Grounding`. `message` в legacy даёт `Communication`, в новой `Grounding/with_users`. Решения не записаны и не обоснованы.
8. **Классы не проверены на эталоне.** Маппинг инструментов в Act-ONOMY и CoALA выбран исследователем. Нет ни второго разметчика, ни проверки согласия.
9. **Неизвестные инструменты уходят в `Other`.** Полного списка покрытия по данным не снято, поэтому охват не измерен.
10. **Эвристика уверенности мыслей условна.** `confidence` считается как доля совпадений лучшего типа, а `Other` (и `Empty`) получает фиксированные `0.0` (фаза 3; было 0.3). Это не вероятность и не сравнимо с LLM.
11. **`is_canary` заявлен в описании, но не фильтруется.** Канареечные задания попадают в выборку.

### Технические
12. **Единый словарь CoALA.** Legacy-дубль словаря CoALA (`ACTONOMY_TO_COALA`) удалён при очистке; остался один `ACTONOMY_TO_coala`. Риск «использовать не тот словарь» снят.
13. **Пустой вход.** При пустом `v_agent_trace_actions` распаковка `t[0]` и `t[1]` упадёт. Нужен ранний выход.
14. **Порядок событий.** `ORDER BY event_order` без `trace_stream_id` не даёт строгого общего порядка, и это уже отмечено в комментарии кода.

### Не проверено
- Колонки `v_agent_trace_actions` (`event_order`, `action_block_index`, `action_status`, `arguments`) не сверены со словарём данных.
- Язык текстов мыслей по моделям не измерен.
- Покрытие инструментов по всем харнесам и моделям не снято.



⚠️ ВНИМАНИЕ: 5 связок имеют <5 мыслей:
harness   model_identifier          
hermes    GigaChat-2-Max                4
opencode  deepseek/deepseek-v4-flash    1
          qwen/qwen3.5-9b               2
unknown   GigaChat-2-Max                4
          openai/gpt-4.1-nano           1