# STATE

## Фаза
**pre-5b fixes (5b-fix)** — правки, делающие прогон 5b сравнимым с `baseline_4b`:
(1) фильтр `valid_for_scoring` в parquet-режиме графа (`--no-filter-valid` + лог
`17857 -> 9791`); (2) новый `data_postgres/download_roles_v2.py` — агрегаты ролей из
**УДАЛЁННОЙ** БД; (3) восстановление 4 вырожденных колонок X (`n_results`,
`n_user_messages`, `n_actions_without_result`, `frac_actions_without_result`) — флагом
`--roles-from` в графе, standalone `data_postgres/postpatch_roles.py` и (диагностика) в
`merge_thoughts_v2.py`. Предыдущая фаза — T1b (правка выгрузки мыслей v2, см. ниже).

## Статус
completed (code + smoke; БД/psql/tmux НЕ запускались; baseline_4b/артефакты НЕ менялись;
коммита нет). Полный прогон (thoughts_v2 + roles_v2 → merge → 5b) запускает пользователь —
см. `PROJECT_MAP.md` раздел 5.

## Что сделано
### Фаза 5b-fix (pre-5b: фильтр `valid_for_scoring` + восстановление ролей) — 2026-12-10 — completed
- **Причина.** В parquet-режиме 4 колонки X вырождались в константы, потому что граф получает
  `full_rows` только из thoughts-parquet, где нет строк `role='tool'/'user'`:
  `n_results` (baseline mean **27.70**) → 0; `n_user_messages` (**1.568**) → 0;
  `n_actions_without_result` → = `n_actions`; `frac_actions_without_result` → **1.0**
  (инвертированный смысл; baseline **0.029**). Это ломает сравнимость 5b с `baseline_4b`.
- **Разведка (Задача 0, read-only).**
  - **0.2 — `tool_call_id` в `actions_json` ЕСТЬ** (проверено на byte-identical
    `missing_parts/<id>.jsonl.gz`; формат — CSV, первое поле = JSON). На 8 цепочках:
    267/267 действий имеют непустой `tool_call_id`. ⇒ anti-join `n_actions_without_result`
    делается **локально**, отдельная колонка `action_tool_call_ids` в `roles_v2` НЕ нужна.
  - **0.3 — overlap:** `baseline_4b` (4 127) **полностью** входит в новые данные
    (`chain_attempt_id` ∩ = **4 127 / 4 127**, «новых» 13 730). Т.е. расхождение чисел с
    baseline (если будет) — НЕ из-за потери цепочек.
  - **0.1 — схема удалённой БД:** MCP/psql недоступны агенту; `role/tool_call_id/stream_kind/
    event_type/event_order` — по коду выгрузок; **СТОП-команда проверки схемы** вынесена в
    `download_roles_v2.py` (docstring) и в отчёт — пользователь выполняет перед запуском.
- **`graphectory_pipeline.py` (Task 1).** В `run_parquet_mode` добавлен фильтр (как в SQL-пути
  `CHAIN_SQL`): `valid = valid_for_scoring.map(to_bool).fillna(False) & model_identifier.notna()
  & harness.notna()`; лог `[parquet] valid_for_scoring filter: {before} -> {after}`; флаг
  `--no-filter-valid` (default — фильтр **ВКЛ**). Импортирован `to_bool`. SQL-путь не тронут.
  **На текущем `features_compact_all.parquet`: `17857 -> 9791`** (`valid_for_scoring`: `t`=9791,
  `f`=6622, `nan`=1444; `unknown` harness 1441 — все non-valid → отсеиваются; after-harness:
  openclaw 2591, opencode 2178, hermes 1882, ouroboros 1664, direct_mcp 1476). Граф `written`
  = цепочки с действиями = **7 542** (у валідных `has_actions=True`). Пересчёт из чек-листа
  `12604 -> ~7767`: 12 604 = все цепочки с действиями (без фильтра), ~7 767 ≈ валідные с
  действиями (7 542) — см. отчёт.
- **`data_postgres/download_roles_v2.py` (Task 2, новый).** Выгрузка агрегатов ролей из
  **УДАЛЁННОЙ** БД (`DEFAULT_CONN` на `pg-ata.humaneconomy.ru`; пароль — `PGPASSWORD`, не
  хранится). Список id — из `features_compact_all.parquet` (17 857). SQL: `count(*) FILTER
  (WHERE role='tool')` → `n_results`, `count(*) FILTER (WHERE role='user')` → `n_user_messages`,
  `array_agg(DISTINCT tool_call_id) FILTER (WHERE role='tool')` → `result_tool_call_ids`. Схема:
  `chain_attempt_id, n_results, n_user_messages, result_tool_call_ids (list<string>)`. Батчи 500,
  timeout 300s, рекурсивное деление батча при таймауте, resume (`roles_v2_done.txt`), ошибки
  (`roles_v2_failed.txt`), один выход `roles_v2.parquet`. Смоук — `--limit 100`.
- **`src/agent_traces/roles_patch.py` (Task 3A, новый).** Общий модуль восстановления:
  `load_roles_df` (→ set[str]), `action_tool_call_ids_by_chain` (список, с повторами — как
  `extract_metrics`), `load_action_tcids_from_parquet`, `restore_result_columns` (с ассертами
  `≥0` и `frac ∈ [0,1]`), `patch_csv`. **Семантика 1:1 с `build_graph`**:
  `n_actions_without_result` = число ДЕЙСТВИЙ с непустым `tool_call_id` вне
  `result_tool_call_ids`; `frac = n_actions_without_result / max(n_actions, 1)`.
- **`graphectory_pipeline.py --roles-from <parquet>` (Task 3A).** После прогона граф патчит свой
  `chain_features.csv`: читает роли + anti-join по уже загруженным `actions_df` (без повторного
  чтения parquet). Так 4 колонки сразу корректны в граф-выходе → попадают в `features.parquet`
  через `build_features.py --chain-features`.
- **`data_postgres/postpatch_roles.py` (Task 3A, новый).** Патч **готового** `chain_features.csv`
  без перегона графа (`--chain-features`, `--roles-from`, `--actions-from`).
- **`merge_thoughts_v2.py --roles-from` (Task 3C, диагностика).** Wide-merge
  (`features_compact_with_thoughts_v2.parquet`) дополнительно получает 4 восстановленные колонки
  (для диагностики; в финальный датасет идут через Шаг 5 графа, не отсюда).
- **Проверка (без БД).** `py_compile` 5 файлов — OK. Смоук `/tmp/smoke_roles.py` (реальные
  цепочки из `missing_parts`): unit `build_sql`/`_normalize`; `restore_result_columns` +
  **cross-check `roles_patch == build_graph`** (синтетические `role='tool'/'user'` строки);
  CLI `graphectory_pipeline.py ... --roles-from` (лог `valid_for_scoring filter: 5 -> 4`,
  значения совпали); `postpatch_roles.py` на «вырожденном» CSV; `merge_thoughts_v2.py --roles-from`
  (диагностика). Всё — **ALL SMOKE OK**. БД/psql/tmux не запускались; baseline не тронут; коммита нет.

### Фаза T1b — правка `download_thoughts_v2.py` / `merge_thoughts_v2.py` — 2026-12-09 — completed
- **Причина (находки по chain `000aef48`, opencode):**
  - `event_type='thinking'` побуквенно дублирует финальный `output` — это не CoT, поэтому
    `--include-thinking` оставлен ВЫКЛЮЧЕННЫМ (дефолт не менялся).
  - `output`/`native` на `event_order=0` — это промт задачи (`[Previous task context] …
    [Current task] …`), а не мысль модели.
  - `opencode.message.completed` — сырой JSON-массив частей (`step-start`/`text`/…); чистый
    текст той же реплики уже лежит в `output`/`native`, поэтому дедуп по тексту их не склеит.
  - Строки `native` вида `timestamp=… level=INFO` — это логи.
- **`download_thoughts_v2.py`.** (1) Из фильтра УБРАН `OR (event_type='opencode.message.completed'
  AND role='assistant')` (поправлены докстринг и SQL; в `ORDER BY` ветка `message`/`thinking`
  сохранена). (2) В `WHERE` добавлено `AND content #>> '{}' NOT LIKE '[Previous task context]%'`
  (промт задачи не выгружаем — прямо в SQL).
- **`merge_thoughts_v2.py`.** В `_NOISE_PREFIXES` добавлены `"[Previous task context]"` и
  `"timestamp="` (первые два в списке, помечены как T1b-дополнения); докстринг обновлён (список
  источников — без `opencode_message_completed`; добавлен абзац про два новых префикса).
- **Проверка без БД (только чтение parquet, `columns=[...]`).** По v1-parquet
  (`features_compact_with_thoughts.parquet`: `thoughts_json`/`thoughts_clean_json`) и по
  `features_thoughts.parquet` (`content`): префиксы/подстроки `[Previous task context]` и
  `timestamp=` — **0 вхождений** (startswith и contains). Значит на v1-сопоставимых данных новые
  правила чисел не меняют. `py_compile` обоих файлов — OK; финальный SQL выведен (`build_sql`,
  оба режима — с/без `--include-thinking`) и `is_noise` (5 кейсов) проверены — см.
  `THOUGHTS_V2_PLAN.md` (раздел (a2)). БД/psql не запускались, коммита нет.
- **`THOUGHTS_V2_PLAN.md`** — добавлен диагностический раздел (a2): заголовки `output` на
  `event_order=0` по 30 chain из `v_chain_attempts` (`stream_kind`, `left(content #>> '{}',30)`,
  `count(*)`).

### Фаза T1 — патч выгрузки мыслей (v2) — 2026-12-09 — completed
- **Причина.** `download_thoughts.py` (v1) брал только `event_type='output' AND stream_kind='tool_trace'`.
  Мысли openclaw (GigaChat) — это `event_type='message', role='assistant', stream_kind='native'`, а
  opencode — `'output'` (native) и `opencode.message.completed`; из-за узкого фильтра покрытие GigaChat
  падало до **45.2%** (см. `GIGACHAT_THOUGHTS_CHECK.md`) вместо ожидаемых 70–95%.
- **Разрешено (исключение из «файлы не менять»):** созданы ТОЛЬКО новые файлы
  `data_postgres/download_thoughts_v2.py`, `data_postgres/merge_thoughts_v2.py`,
  `THOUGHTS_V2_PLAN.md`. Существующие файлы и v1-parquet не менялись.
- **`download_thoughts_v2.py`.** Фильтр: `event_type='output'` ИЛИ (`'message'`/`'opencode.message.completed'`
  AND `role='assistant'`) ИЛИ `event_type='thinking'` (только с `--include-thinking`, по умолчанию ВЫКЛ);
  `content IS NOT NULL`, `length(trim(content #>> '{}')) > 2`,
  `COALESCE(stream_kind,'') NOT IN ('stdout','stderr','stdoutstderr')`; текст — только `content #>> '{}'`;
  в Python-строке `'{{}}'`. Дедуп `DISTINCT ON (chain_attempt_id, step_attempt_id, content_txt)` с
  приоритетом `stream_kind`: `tool_trace>bridge>native>прочее`, затем `event_type`: `output>message>thinking`,
  затем `event_order`, `trace_stream_id`. Колонки: `chain_attempt_id, step_attempt_id, trace_stream_id,
  event_order, content, tool_call_id, event_type, stream_kind`. Вывод — `thoughts_v2_parts/part_<ts>.parquet`;
  resume — `thoughts_v2_done.txt` (только успешные батчи); ошибки — `thoughts_v2_failed.txt`; рекурсивное
  деление батча при таймауте; флаги `--limit --batch-size 50 --timeout 300 --out-dir --done-file`.
  `model_failure` НЕ фильтруется.
- **`merge_thoughts_v2.py`** (только parquet, chunked). Читает base = v1-снимок, удаляет старые
  thoughts-колонки, присоединяет v2 (сортировка `chain_attempt_id, step_attempt_id, event_order`) и пишет
  `features_compact_with_thoughts_v2.parquet`. Колонки как в v1 (`n_thoughts, thoughts_json,
  thoughts_clean_json, n_noise, n_thoughts_clean`) + новые `n_thoughts_source_<event_type>`.
  Очистка воспроизводит v1: `clean = [t for t in raw if not is_noise(t)]` (без dedup/`is_meaningful_text`).
- **Ключевая находка (реверс-инжиниринг `is_noise`).** Скрипт v1-мерджа в репо отсутствует (запускался
  ad-hoc); семантика восстановлена из v1-parquet. `thoughts_clean_json` = `thoughts_json` минус строки,
  для которых истинно `is_noise`: `NO_REPLY`, `[assistant turn failed before producing content]`,
  префикс `⚠️`, `custom rejected this request as malformed`,
  `API call failed after 3 retries`, `I ran out of steps for this turn`, `OpenClaw stopped this turn`,
  `I cannot help currently because`, `Я не могу работать с файлами PowerPoint`, а также цельный JSON-объект с
  ключом `delivery_control`. **Проверка:** этот фильтр воспроизвёл `thoughts_clean_json` ровно —
  **0 расхождений из 17 857 цепочек** (2 802 «шумных» реплики). `is_meaningful_text` из v1-очистки НЕ
  применялся (напр. `MEDIA:*`/`<unk>`/`\n\ndone` оставались) — поэтому в v2 тоже не применяется.
- **Проверено без БД:** `py_compile` обоих файлов — OK; `build_sql(...)` на тестовых id вывел
  корректный SQL (с `content #>> '{}'`, без thinking / с thinking); синтетический прогон `merge_thoughts_v2.main()`
  на 50 цепочках — корректные колонки и суммы. SQL-строку и команды см. `THOUGHTS_V2_PLAN.md`.
- **Совместимость с `graphectory_pipeline.py --thoughts-from`.** `load_thoughts_df`
  (`parquet_source.py:387`) читает `chain_attempt_id, step_attempt_id, step_index, event_order, stream_kind,
  role, tool_call_id, trace_stream_id, content`. Колонки v2 (`content`, `stream_kind` + `event_type`) →
  предупреждения только о `role` (default `assistant`, корректно) и `step_index=None`; **`stream_kind`
  теперь реальный** (в v1 подставлялся `tool_trace`) → дедуп `taxonomy.dedup_thoughts` корректно приоритезирует
  `native`. `event_type` pipeline'ом не читается (диагностическая).

### Подготовка кода к перезагрузке данных — 2026-12-06 — completed
- **Зачем.** Параллельно загружается обновлённая БД (~100 ГБ): появятся новые модели → вырастет число
  bundle-классов. Цель — сделать код устойчивым к масштабированию ДО запуска. Причина правок — находки
  `PHASE3_REVIEW.md` (top-3: двойной порог `len<=5`, разные ключи дедупа мыслей, молчаливый skip цепочки).
- **⛔ Артефакты `baseline_4b` НЕсравнимы с новым прогоном.** `features.parquet` (4127×128),
  `reports/4b/`, `models/4b/` посчитаны ДО унификации порога (`is_meaningful_text`) и дедупа
  (`dedup_thoughts` + `canon_content_for_hash`) — эти правки меняют числа `n_*_thoughts`, число строк в
  `thoughts_with_taxonomy.csv` и, как следствие, X. **При перезагрузке данных переименовать текущие
  артефакты в `*_baseline_4b` (для сравнения) и только потом перегенерировать.**
- **Список исправленных мест (номера строк: до → после):**
  - **Task 1 (graphectory)** — молчаливый skip. Было: `try/except` с `print("[skip {cid}]")` и `continue`
    (`graphectory_pipeline.py:903-908`), файла-диагностики нет. Стало: константы `SKIP_FIELDS`/`DEFAULT_SKIPS_OUT`
    (`:133-138`), `open_skips_writer` (`:812`, перезапись + заголовок всегда), `--skips-out` (`:842`),
    запись пропуска с `chain_attempt_id/error_type/error_message/occurred_at` (`:940-948`), финальная
    сводка `total_chains_in/written/skipped/skip_reasons(top-5)` (`:971-979`). Пропущенные цепочки в
    `chain_features.csv` НЕ попадают (поведение сохранено), но видны в `data/processed/graph_skips.csv`.
  - **Task 2 (единый порог)** — было два порога: `taxonomy.py:866` (`df["text"].str.len() > 5`, RAW) и
    `graphectory_pipeline.py:319` (`len(text.strip()) <= 5`); логика «служебности» инлайн в
    `_strip_service_text` (`taxonomy.py:680-689`). Стало: `_is_service_only` (`taxonomy.py:664`, единый
    источник), `_strip_service_text` (`:685`, поведение без изменений), `is_meaningful_text` (`:706`);
    `taxonomy.py:957` → `df[df["text"].apply(is_meaningful_text)]`; `graphectory_pipeline.py:331` →
    `if not is_meaningful_text(text): return "Empty"` (импорт `:40-43`). `classify_thought` сохраняет
    внутреннюю защиту (пустая/короткая → `Empty`).
  - **Task 3 (единый дедуп)** — было: `taxonomy.py:851-859` ключ `(chain, step, event_order, role)` +
    приоритет потока; `graphectory_pipeline.py:504-519` ключ `(step_attempt_id, md5(content::text))` (два
    несовместимых хэша). Стало: `canon_content_for_hash` (`taxonomy.py:718`) и `dedup_thoughts`
    (`taxonomy.py:742`, ключ `(chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content)))`,
    приоритет `native>tool_trace>bridge`, стабильная сортировка `prio→event_order→_ord`); `taxonomy.py:947`
    и `graphectory_pipeline.py:521,523` используют хелпер.
  - **Task 4 (model_family)** — `build_features.py`: `classify_model_family` (`:104`) остаётся fallback,
    добавлен `resolve_model_family` (`:113`, приоритет колонки `model_family` из БД, NULL → regex);
    `build_features` берёт семейство через него и возвращает `family_stats` (`:238,254`); в отчёт —
    раздел «2.1. Источник model_family» (`:402`). Комментарий к `MODEL_FAMILY_RULES` (`:58-62`) помечен
    как FALLBACK.
  - **Task 5 (train устойчивость к N классов)** — `max_iter=2000` (`train.py:348`) → `LR_MAX_ITER=5000`
    (`:70`) + warning при `n_iter_>=max_iter` (`:420-429`); добавлен `--lgbm-n-estimators`
    (`:997`, default `DEFAULT_LGBM_N_ESTIMATORS=300`, `:68`); `make_splits` (`:298`) переписан на редукцию
    `n_splits=max(2,min_class_count)` + `WARNING: n_splits reduced from X to Y` (`:320`) + СТОП при `<2`
    (`:323-326`) + СТОП с полным traceback при падении `StratifiedGroupKFold` (`:304-308`); `resolve_n_splits`
    (`:153`) переписан; добавлен `validate_target_classes` (`:123`, ≥2 строк/класс, ≥2 классов, warning при
    >100) — вызов `:507`.
  - **Task 6 (model_family диагностика)** — при `--target model_family` и >10 классах печатается
    `model_family diagnostic: N классов, macro-F1 на N классах имеет высокую дисперсию...` (`train.py:508-514`).
    macro-F1 и weighted-F1 считаются для всех target (проверено, `:526-527`); новых флагов не добавлялось.
- **Проверка.** `py_compile` по всем 4 файлам — OK. Smoke-тесты (без перегенерации артефактов, `.env` не
  читался — `dotenv.load_dotenv` заглушён, БД не подключалась): `is_meaningful_text` (11 кейсов),
  `canon_content_for_hash` (dict/str совпали), `dedup_thoughts` (3→2, выжил native; разные тексты на одном
  `event_order` не схлопнуты), `_thought_type_of`, `open_skips_writer` (заголовок + перезапись),
  `resolve_model_family` (БД приоритетнее regex, NULL → regex), `resolve_n_splits`/`validate_target_classes`/
  `make_splits` (редукция 5→3 + note, СТОП при <2). Все — ALL OK.
- **Known gaps — НЕ изменились:** `dataset_task_id` отсутствует (split — fallback `chain_attempt_id`),
  `is_canary` не добавлен ковариатой, CPA-признаки НЕ входят в X. Спецификация X (120 колонок) и модели
  (LR + LightGBM) НЕ менялись.
- Не коммитилось (коммит делает пользователь).

### Фаза 5a (подготовка кода к parquet-pipeline) — 2026-12-09 — completed
- **Зачем.** Источник переезжает с БД/CSV на parquet: `data_postgres/features_compact_all.parquet`
  (17 857 × 20, action-only, `actions_json` до 226 МБ/строку) + отдельный thoughts-parquet.
  Код готовился ЗАРАНЕЕ, полный прогон на 17 857 и обучение **НЕ выполнялись**, БД/`.env`
  не читались, `actions_json` прочитан ≤ 5 строк (3), `features_baseline_4b.parquet` не тронут,
  коммита нет.
- **Recon `actions_json`** → `ACTIONS_JSON_SCHEMA.md`. Тип — `large_string` (JSON-список dict).
  37 ключей уровня 1: `tool_name` (не `action`!), `arguments`, `trace_stream_id`, `event_id`
  (**строка**, не int → `event_order` = позиционный индекс), `outcome`, `result_text_wire`
  (не `result_text`), `step_attempt_id`, `tool_call_id` (+ `order`/`seq`/`global_order`/
  `stream_sequence`, `action_block_index`, `agent_session_key`). Сопоставление полей — в отчёте.
- **Новый модуль `src/agent_traces/parquet_source.py`:** `iter_parquet_rows` (батчи через
  pyarrow, `row_groups`), `parse_actions_json` (str/list/dict/None → нормализованные dict'ы;
  ошибка → `[]` + warn), `load_actions_df` (chunked, опц. `chain_ids` — читает только нужные
  row group), `load_metadata_df` (без `actions_json`, `full_pass` → bool/None),
  `load_thoughts_df` (переименование `content`→`content_json`, дефолты `role`/`stream_kind`/`step_index`).
- **Адаптеры:**
  - `taxonomy.run_actions_pipeline_from_df(actions_df, out_path)` (+ хелпер `_label_actions_df`);
    SQL-путь `run_actions_pipeline` **не тронут**;
  - `graphectory_pipeline.py`: флаги `--actions-from` / `--thoughts-from` / `--metadata-from` /
    `--limit-chains`; `run_parquet_mode(args)` (SQL-путь main() не тронут); при отсутствии
    `--thoughts-from` — **СТОП `exit 1`**;
  - `build_features.py`: `--chain-features` (`--chains` — deprecated alias), `--metadata-from`
    (dataset_task_id/is_canary из parquet), `to_bool` для `full_pass`, отчёт-строка
    `harness=unknown: N (X%) — оставить как класс` и таблица покрытия `MODEL_FAMILY_RULES`.
- **Тесты.** `tests/test_parquet_source.py` — **11 passed, 0 failed** (runner без pytest).
  Smoke `parse_actions_json` на 3 реальных строках (1/20/2615) → DataFrame 2 636 × 13, непустые
  `action`/`arguments`/`event_order`.
- **Smoke parquet-CLI.** `graphectory_pipeline.py --actions-from --thoughts-from --metadata-from
  --limit-chains 2` на микро-parquet → **2 chains × 72 колонки**, `n_thoughts=2`; STOP-гард
  (`--actions-from` без `--thoughts-from`) → `exit 1`.
- **Покрытие `MODEL_FAMILY_RULES`:** **21 из 24** (unknown: `google/gemini-2.5-flash-lite`,
  `google/gemma-3-4b-it`, `openrouter/auto`; порог «>3» не превышен).
- **Шаг 5 ВЫПОЛНЕН** на реальных данных: `--metadata-from features_compact_all.parquet
  --thoughts-from features_thoughts.parquet --limit-chains 3` → **3 строки × 72 колонки**, 0
  пропусков; real thoughts посчитаны (`direct_mcp` `n_thoughts=12`, `opencode` `n_thoughts=2`,
  `openclaw` `0`). Thoughts-parquet докачан: **27 812 строк / 8 345 попыток**, `tool_call_id`
  везде NULL → дефолт `role='assistant'` корректен. Действия — из byte-identical
  `missing_parts/<id>.jsonl.gz` (лимит ≤5 строк `actions_json` соблюдён).
- **Документы:** `PARQUET_PIPELINE.md` (входные форматы, команды, ограничения, проверка
  `graph_skips.csv`), `ACTIONS_JSON_SCHEMA.md` (справочник по `actions_json`).
- Не коммитилось (коммит делает пользователь).

### Фаза 4b (обучение baseline LR + LightGBM) — 2026-12-04 — VERIFIED
- **Реализация — `src/agent_traces/train.py`** (каркас 4a расширен до обучения, НЕ заглушка). Для каждой
  цели: load-time фильтр → `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)`
  (каскадный fallback 5→3→2; ни один target fallback не потребовал) → LR и LightGBM по фолдам →
  метрики/confusion/OOF/importance/модели. **Финальная модель на всех данных НЕ обучалась** (4b — только
  CV). Запуск: `python src/agent_traces/train.py --target all` (`all` = bundle+harness+model_family).
- **Спецификация X — 120 колонок**, одинакова для всех трёх target. Исключены: `bundle`, `harness`,
  `model_family`, `model_identifier`, `chain_attempt_id`, `dataset_task_id` (в parquet отсутствует),
  `xepv_hash`, `xepv_sequence`, `status`. Нечисловых колонок среди X нет (проверка в коде — СТОП при
  нечисловой).
- **group_col:** `dataset_task_id` отсутствует → fallback `chain_attempt_id` (warning; групповая защита
  от утечки деградирует — как в 4a).
- **Фильтр классов (load-time):** `bundle` min 50 → 24→**14** классов (4127→**4025** строк), отброшено 10
  редких (`direct_mcp_stealth` 26, `openclaw_kimi` 18, `opencode_kimi` 15, `openclaw_deepseek` 13,
  `opencode_qwen` 11, `hermes_qwen` 10, `openclaw_qwen` 6, `hermes_deepseek`/`ouroboros_qwen`/
  `opencode_deepseek` по 1). `harness` → 5/5 (4127 строк). `model_family` min 10 → 6/6 (4127 строк).
- **Таблица результатов (mean ± std по 5 фолдам):**

  | target | model | macro-F1 | weighted-F1 | top-2 | macro-F1 (pooled OOF) |
  |---|---|---|---|---|---|
  | bundle | LR | 0.9028 ± 0.0109 | 0.9459 ± 0.0052 | 0.9893 | 0.9031 |
  | bundle | LGBM | 0.9315 ± 0.0090 | 0.9706 ± 0.0036 | 0.9933 | 0.9311 |
  | harness | LR | 0.9775 ± 0.0048 | 0.9758 ± 0.0050 | 0.9959 | 0.9775 |
  | harness | LGBM | 0.9892 ± 0.0033 | 0.9884 ± 0.0035 | 0.9985 | 0.9892 |
  | model_family | LR | 0.7036 ± 0.0247 | 0.9232 ± 0.0094 | 0.9826 | 0.6976 |
  | model_family | LGBM | 0.7478 ± 0.0488 | 0.9617 ± 0.0044 | 0.9896 | 0.7487 |

- **Ключевой вывод (bundle vs диагностика):** bundle (macro-F1 **0.9315**, LGBM) занимает промежуточное
  положение — **хуже harness** (0.9892), но **лучше model_family** (0.7478). Основной разделяющий сигнал
  признаков — harness (отделим почти идеально; вероятно, harness-специфичные артефакты признаков);
  добавление model_family ВНУТРИ каждого harness снижает качество, особенно на glm/stealth. Top-5 ошибок
  bundle (LGBM): `direct_mcp_glm→direct_mcp_gigachat` (14), `opencode_glm→opencode_stealth` (14),
  `opencode_stealth→opencode_glm` (10), `hermes_gigachat↔openclaw_gigachat` (по 7). Ошибки: **61.9%**
  внутри одного harness, **32.2%** внутри одной model, 5.9% прочие.
- **Артефакты:** `PHASE4B_REPORT.md`; `reports/4b/<target>_folds.json` и
  `reports/4b/<target>_<model>_{metrics.json,confusion.csv,oof.csv,feature_importance.csv}`;
  `models/4b/<target>_lr.joblib`, `<target>_lgbm.joblib`, `<target>_lgbm_fold0.txt` (Booster). Директории
  `reports/4b/` и `models/4b/` добавлены в `.gitignore`.
- **Отклонения от спеки (обосновано):** (1) sklearn ≥ 1.7 удалил параметр `multi_class` у
  `LogisticRegression` → флаг НЕ передаётся (для `lbfgs` мультиномиальный режим теперь дефолт, поведение
  эквивалентно); (2) `n_jobs=-1` у LR оставлен, но в sklearn ≥ 1.8 он no-op (FutureWarning); (3) ранняя
  остановка LGBM — на внутреннем validation-фолде ВНУТРИ train (не на test), чтобы не подглядывать в
  тест; (4) `eval_set=` (не `eval_X`/`eval_y`) — ради совместимости версий lightgbm (4.7 печатает
  deprecation-нотис). solver LR = `lbfgs` (по размеру задачи ~120 признаков × ~4k строк).
- **Ограничения:** 4127 строк, 14 bundle-классов, минимальный 58 (`ouroboros_glm`) → шумно на малых
  классах; `dataset_task_id` нет (утечка не защищена); `model_family` DERIVED; гиперпараметры не тюнились;
  `is_canary` как ковариата не учтён.
- Не коммитилось (коммит делает пользователь); БД/`.env`/повтор графа/taxonomy не запускались.

### Фаза 4a (подготовка данных) — 2026-12-04 — VERIFIED
- **Артефакты:** `data/processed/features.parquet`; вход графа — `chain_features.csv`; вход действий —
  `CSV/actions_with_taxonomy.csv`. Сборщик — `src/agent_traces/build_features.py`, каркас обучения —
  `src/agent_traces/train.py`. Отчёт — `PHASE4A_REPORT.md`. Модели НЕ обучались, split/метрики НЕ считались.
- **features.parquet:** **4127 строк**, **4127 уникальных `chain_attempt_id`** (дублей 0), 128 колонок.
- **Верификация 3.2b (blocking) — verified.** `features.parquet` собран из ПОЛНОГО прогона графа ПОСЛЕ
  фикса 3.2b (не `--limit`, не прогон до фикса). Суммы по всем 4127 строкам:
  `sum(n_other_thoughts)=1737` (коридор 1500–2500, ≈1737), `sum(n_reasoning_thoughts)=813` (≈813),
  **`sum(n_*_thoughts)`=11567** (коридор 11000–12500, ≈11567). До-фикс было бы `12867` / `…` / `22699`.
- **Распределение классов (обрезка редких классов В parquet НЕ делалась — только load-time в `train.py`):**
  - `bundle`: **24** класса до фильтра → **14** после `--min-class-samples 50` (отброшено 10:
    `direct_mcp_stealth`, `hermes_deepseek`, `hermes_qwen`, `openclaw_deepseek`, `openclaw_kimi`,
    `openclaw_qwen`, `opencode_deepseek`, `opencode_kimi`, `opencode_qwen`, `ouroboros_qwen`).
  - `harness`: **5** / **5** (все ≥50).
  - `model_family`: **6** до → **6** после `--min-class-samples 10`; **3** при пороге 50
    (`gigachat` 3249, `stealth` 432, `glm` 370).
- **`MODEL_FAMILY_RULES` (DERIVED из `model_identifier`; колонки `model_family` в CSV нет):**

  | token в `model_identifier` | `model_family` | наблюдённые `model_identifier` (count) |
  |---|---|---|
  | `gigachat` | `gigachat` | `GigaChat-3.5-432B-A28B` (3086), `GigaChat-2-Max` (138), `GigaChat-3-Ultra` (25) |
  | `stealth` | `stealth` | `stealth/ox-alpha` (432) |
  | `glm` | `glm` | `z-ai/glm-5.3-flash` (222), `z-ai/glm-5.2` (133), `z-ai/glm-5.3` (15) |
  | `kimi` | `kimi` | `moonshotai/kimi-k3` (33) |
  | `deepseek` | `deepseek` | `deepseek/deepseek-v4-flash` (15) |
  | `qwen` | `qwen` | `qwen/qwen3.5-9b` (12), `qwen/qwen3.6-27b` (9), `qwen/qwen3.7-flash` (7) |
  | `llama` | `llama` | (нет в данных) |
  | `mistral` | `mistral` | (нет в данных) |
  | `gpt` | `openai` | (нет в данных) |

  **Неразрешённых `model_identifier` → `other` нет** — все 12 идентификаторов (4127 строк) разрезолвлены.
- **`train.py` (каркас, фаза 4b — заглушка):** `--group-col` (default `dataset_task_id`, отсутствует →
  fallback `chain_attempt_id` + warning; явно заданная отсутствующая колонка → `KeyError`/exit 1);
  `--min-class-samples-target` (`bundle=50,harness=50,model_family=10`; приоритет per-target > global >
  default 50; в лог — `min-class-samples for target '<t>' = <N> (source: per-target|global|default)`).
  Число классов не хардкодится. Проверки прогонов: `bundle` → 14 классов, `harness` → 5,
  `model_family --min-class-samples-target model_family=10` → 6.
- **Known gaps фазы 4a:**
  - `dataset_task_id` и `is_canary` в выгрузке отсутствуют → появятся при следующей выгрузке; split в 4b —
    временный fallback на `chain_attempt_id` (group leakage protection деградирует).
  - 3829 attempts в actions без matching graph row (**7956** уникальных `chain_attempt_id` в
    `actions_with_taxonomy.csv` vs **4127** в графе) → устранится при полном прогоне/новой выгрузке.
  - Известное расхождение 3.2b (сумма графа vs CSV taxonomy) — **не блокер для 4a**.
- Не коммитилось (коммит делает пользователь); БД/`.env`/повторный прогон графа/taxonomy не запускались.

### Фаза 3.2b (фикс `Other` в графе) — 2026-12-04
- **Причина расхождения.** `taxonomy.run_thoughts_pipeline` (`taxonomy.py:866`) отсекает
  `text.len() <= 5` **ДО** `classify_thought`, а `graphectory_pipeline._thought_type_of`
  (`:301-321`) этот порог не применял → пустые/короткие строки шли в `classify_thought`,
  который на всё несовпавшее возвращает `Other`. Отсюда `n_other_thoughts = 12867` в графе
  против `Other = 1971` в `thoughts_with_taxonomy.csv`.
- **Фикс (`graphectory_pipeline.py`).** В `_thought_type_of` после
  `_strip_service_text(_extract_text(content_json))` добавлено
  `if not text or len(text.strip()) <= 5: return "Empty"` — пустой/короткий текст теперь
  `Empty` (мыслью не считается), а не `Other`. Обновлён пояснительный комментарий.
- **`extract_metrics` / счётчики — без изменений.** Цикл подсчёта (`build_graph`, `:523-...`)
  инкрементит только Planning/Reflecting/Reasoning/Verification/Completion/Other, поэтому
  `Empty` и так не входит ни в один `n_*_thoughts`. `n_assistant_messages` считает ВСЕ
  дедуплицированные реплики ассистента независимо от типа (включая `Empty`) и фиксом не
  меняется → знаменатели `frac_*_thoughts` (`_frac_thoughts`, `:563-569`) не меняются.
- **`py_compile` → OK**; `git diff --stat` = `graphectory_pipeline.py | 12 ++++++++++--`
  (+10/-2). БД/полный прогон не запускались, коммита нет.
- **Оценка in-memory (без БД).** Unit: 4/12 синтетич. кейсов `Other/Completion → Empty`
  (`""`-JSON, `"OK"`, `"Done"`, `"hello"`); реальные мысли и tool_use-only — без изменений.
  Агрегат **BEFORE** (`chain_features.csv`): `SUM(n_*_thoughts) = 22699`,
  `n_other = 12867`, `n_assistant_messages = 53175`. **AFTER** (оценка): `n_other ≈ 1971`
  (цель 1800–2500), `SUM(n_*_thoughts) ≈ 11803` (цель 11000–12500); распределение в
  `thoughts_with_taxonomy.csv` (12436 строк, Other=1971) — это и есть цель, т.к. фикс
  выравнивает граф по тем же функциям и порогу `len<=5`. `n_assistant_messages = 53175`
  не меняется.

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
- **5b-fix: фильтр `valid_for_scoring` в parquet-режиме ВКЛ по умолчанию** (как в SQL-пути):
  `valid_for_scoring IS TRUE AND model_identifier IS NOT NULL AND harness IS NOT NULL`. Флаг
  `--no-filter-valid` отключает. Ориентир на текущем parquet: `17857 -> 9791`; `unknown` harness
  (1441) — тестовые прогоны, все non-valid → отсеиваются сами;
- **5b-fix: 4 колонки X восстанавливаются из агрегатов `roles_v2`** (не из full_rows графа).
  `n_results`/`n_user_messages` — из `roles_v2` (`fillna(0)`); `n_actions_without_result` —
  локальный anti-join по `tool_call_id`; `frac = n_actions_without_result / max(n_actions, 1)`.
  Реализация: `roles_patch.py`, флаг графа `--roles-from`, `postpatch_roles.py`, `merge_thoughts_v2.py
  --roles-from` (диагностика). Семантика сверена с `build_graph` (cross-check);
- **5b-fix: роли тянем из УДАЛЁННОЙ БД** (`pg-ata.humaneconomy.ru`) — только там 13 730 «новых»
  цепочек. Список id — из `features_compact_all.parquet` (17 857), не из локального CSV;
- **5b-fix: `features_compact_all.parquet` — из удалённой БД; `baseline_4b` — из локальной.**
  Overlap: `baseline_4b` полностью ⊂ новых (4 127 / 4 127), «новых» 13 730;
- **HIGH-находки фазы 3 сняты (закрыты в `858592cf`).** Двойной порог → `is_meaningful_text`;
  разные ключи дедупа мыслей → единый `taxonomy.dedup_thoughts` (разведка B1–B3 подтвердила:
  `build_graph` вызывает `dedup_thoughts`, ключ `(chain_attempt_id, step_attempt_id,
  md5(canon(content)))`); silent skip → `graph_skips.csv`. См. `PHASE3_REVIEW.md` §6.
- **Фаза 3.2: граф и таксономия — один источник (`taxonomy.py`).** Дублирующие ключевые слова
  мыслей в `graphectory_pipeline.py` удалены; тип мысли считается импортированными
  `_extract_text`/`_strip_service_text`/`classify_thought`, поэтому `n_*_thoughts` в графе
  согласованы с `thoughts_with_taxonomy.csv`. `frac_*_thoughts` — от `n_assistant_messages`
  (та же база, что у `frac_planning_thoughts`); `Empty` никуда не входит.
- **Фаза 3.2b: пустой/короткий (`<6` символов) текст → `Empty`, не `Other`.** `_thought_type_of`
  применяет тот же порог (`len(text) <= 5`), что `taxonomy.run_thoughts_pipeline` — иначе
  `classify_thought` на короткой строке возвращает `Other` и раздувает `n_other_thoughts`.
  `Empty` не входит ни в один `n_*_thoughts`; `n_assistant_messages` и знаменатели
  `frac_*_thoughts` НЕ меняются (считаются по всем репликам, включая `Empty`).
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
- **Pre-load (2026-12-06): единый порог «осмысленности» — `is_meaningful_text`.** Порог `len(strip())>5`
  и проверка служебных токенов (`NO_REPLY`/`MEDIA:*`/`<unk>`/`<|...|>`) теперь в ОДНОЙ функции
  (`_is_service_only` + `is_meaningful_text`); граф и taxonomy используют её же. Это устраняет двойной
  порог (`taxonomy.py:866` RAW vs `graphectory_pipeline.py:319` strip) из ревизии фазы 3.
- **Pre-load: единый дедуп мыслей — `dedup_thoughts` + `canon_content_for_hash`.** Ключ
  `(chain_attempt_id, step_attempt_id, md5(canon_content_for_hash(content)))`, приоритет потока
  `native>tool_trace>bridge`; канонизация dict/list через `json.dumps(sort_keys=True)` делает совместимыми
  jsonb-объект (taxonomy) и `content::text` (граф). Для строк канонизация не выполняется — совпадение
  гарантировано только при идентичном форматировании JSON (задокументировано в docstring, не «чинится» молча).
- **Pre-load: `model_family` — приоритет колонки из БД, regex — fallback.** `resolve_model_family`
  (`build_features.py`) берёт `model_family` из выгрузки, если она есть и не NULL; иначе — `MODEL_FAMILY_RULES`.
  В отчёт логируются: строк из БД, строк regex, `other` и список неразрешённых `model_identifier`.
- **Pre-load: `train.py` устойчив к росту числа классов.** `n_splits` режется по `min_class_count`
  (`max(2, min_class_count)`, warning при редукции, СТОП при `<2` и при падении `StratifiedGroupKFold` с
  traceback); `LR max_iter=5000` + warning при невхождении; `--lgbm-n-estimators` (default 300, дефолт не
  менялся); `validate_target_classes` (≥2 строк/класс, ≥2 классов, warning при >100).
- **Pre-load: `model_family` диагностика.** При `--target model_family` и >10 классах — строка
  `model_family diagnostic: N классов, macro-F1 ... высокая дисперсия ...`; macro-F1 и weighted-F1 считаются
  для всех target (weighted-F1 информативнее при доминировании `gigachat`).
- **Pre-load: при новых данных поднять дефолт для `model_family` с 10 до 30 ЧЕРЕЗ СУЩЕСТВУЮЩИЙ ФЛАГ**
  `--min-class-samples-target model_family=30` (код не меняем; с ростом числа семейств до 15–20 останется
  достаточно примеров на класс).

## Открытые вопросы (нужен ответ пользователя)
- **5b-fix — из какой БД тянуть МЫСЛИ (`download_thoughts_v2.py`)?** `features_compact_all.parquet`
  (17 857) собран из **удалённой** БД; если мысли брать из **локальной** `ata_logs_import`
  (~4 127), покрытие по harness (Шаг 4.6) порвётся. Скорее всего, и мысли — из удалённой
  (`CONN_ROLES`). В `THOUGHTS_V2_PLAN.md` пока указана локальная `CONN` — уточнить до полного прогона.
- **5b-fix — числа фильтра (к сведению).** Чек-лист ориентировал на `12604 -> ~7767`; на текущем
  `features_compact_all.parquet` фильтр даёт `17857 -> 9791` (граф `written`≈7 542). 12 604 =
  цепочки с действиями БЕЗ фильтра; ~7767 ≈ валідные с действиями (7 542). Точные числа — из логов прогона.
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
- **T1/T1b — ждём от пользователя** (агент не запускал): ~~(1) проверить `event_type='thinking'` у
  chain `000aef48-d9f7-5677-843f-0b1ae1347df0` и решить судьбу `--include-thinking`~~ — **закрыто в
  T1b**: thinking побуквенно дублирует финальный output (не CoT) → флаг оставлен ВЫКЛЮЧЕННЫМ.
  Осталось: (2) тест `--limit 100` в `/tmp/thoughts_v2_smoke`; (3) полная перекачка
  `download_thoughts_v2.py` в tmux; (4) один раз переименовать v1-снимок в
  `features_compact_with_thoughts_v1_tooltrace_only.parquet` и прогнать `merge_thoughts_v2.py`;
  (5) диагностика (a2) заголовков `output`@`event_order=0`. Команды — в `THOUGHTS_V2_PLAN.md`.
- **T1 — открыто:** скрипт v1-мерджа (`features_compact_with_thoughts.parquet`) в репозитории не найден —
  его функция `is_noise` восстановлена из данных (0 расхождений), но если у пользователя сохранился
  оригинал — сверить наборы паттернов.

## Что дальше (следующая фаза)
- **5b-fix → 5b (после команд пользователя, `PROJECT_MAP.md` раздел 5):** запустить
  `download_thoughts_v2.py` (+ `download_roles_v2.py` параллельно, из удалённой БД) → merge wide
  (+`--roles-from`) → собрать `thoughts_v2_long.parquet` → граф 5b
  `--thoughts-from thoughts_v2_long.parquet --roles-from roles_v2.parquet` → верифицировать
  `n_results mean ≈ 25–30`. Учесть открытый вопрос про БД мыслей.
- **T1/T1b (после команд пользователя):** собрать `features_compact_with_thoughts_v2.parquet`, проверить
  рост покрытия (`sum n_thoughts` > 27 812; появились `message`/`native`; `opencode.message.completed`
  ИСКЛЮЧЁН в T1b); далее — прогон 5b (`graphectory_pipeline.py --thoughts-from ...`, `n_*_thoughts`)
  на расширенном наборе мыслей.
- Полный прогон графа после фикса 3.2b **выполнен**; `features.parquet` собран. **Фаза 4a — completed
  (verified).** Обучение baseline **выполнено** в фазе 4b (LR/LightGBM, CV) — см. «Фаза 4b» выше.
  **Фаза 4b — completed (verified).**
- **Фаза 4c (в этом чате НЕ начинать):** интерпретация результатов 4b — разбор
  `reports/4b/<target>_<model>_feature_importance.csv` (top-30) и confusion matrix (разделы 6–7
  `PHASE4B_REPORT.md`), проверка harness-специфичных артефактов признаков (harness предсказывается почти
  идеально). После появления `dataset_task_id` в новой выгрузке — честный групповой split и переоценка;
  колонку-ковариату `is_canary` добавить после следующей выгрузки.
- **После перезагрузки БД (это и есть следующая фаза; в этом чате НЕ начата):** (1) переименовать текущие
  артефакты в `*_baseline_4b` (для сравнения) → (2) перегенерировать `chain_features.csv`,
  `thoughts_with_taxonomy.csv`, `actions_with_taxonomy.csv`, `features.parquet` → (3) проверить
  `data/processed/graph_skips.csv` (диагностика пропущенных цепочек: `total_chains_in/written/skipped`) →
  (4) переобучить 4b с `--min-class-samples-target model_family=30` (и, при необходимости,
  `--lgbm-n-estimators <N>`) → (5) сравнить с `*_baseline_4b`. **Помнить:** `baseline_4b` НЕсравним с новым
  прогоном из-за унификации порога и дедупа (см. запись «Подготовка кода к перезагрузке данных»).

## Артефакты
- AUDIT_REPORT.md — разделы 3–5 (карта, согласованность, диагностика Other).
- BASELINE_PLAN.md — план baseline (раздел 6).
- CLEANUP_PLAN.md — план очистки A/B/C/D (раздел 7).
- MERGE_PLAN.md — план слияния категории B (фаза 2.2a).
- EXTRACTION_INSTRUCTIONS.md — как прогнать экстракцию после фиксов фазы 3.
- PHASE4A_REPORT.md — отчёт фазы 4a (аудит входов, верификация 3.2b, group-col fallback,
  per-target min-class-samples).
- src/agent_traces/build_features.py — сборка `features.parquet` (граф + агрегаты actonomy/subaction + `bundle`).
- src/agent_traces/train.py — реализация фазы 4b (split / LR / LightGBM / метрики / артефакты).
- PHASE4B_REPORT.md — отчёт фазы 4b (X, фильтр, split, метрики, confusion, ограничения).
- reports/4b/ — метрики, confusion, OOF, feature importance, индексы фолдов (gitignored).
- models/4b/ — модели CV-фолдов LR/LGBM + LGBM Booster fold0 (gitignored).
- data/processed/features.parquet — единый датасет (4127 строк × 128 колонок).
- STATE.md — этот файл.
- data_postgres/download_thoughts_v2.py — выгрузка мыслей v2 (широкий фильтр потоков; фаза T1).
- data_postgres/merge_thoughts_v2.py — сборка `features_compact_with_thoughts_v2.parquet` (+`n_thoughts_source_*`).
- THOUGHTS_V2_PLAN.md — команды для пользователя (thinking-чек, `--limit 100`, полная перекачка в tmux, merge).
- src/agent_traces/roles_patch.py — восстановление 4 колонок X из агрегатов `roles_v2` (фаза 5b-fix).
- data_postgres/download_roles_v2.py — выгрузка агрегатов ролей (`n_results`/`n_user_messages`/`result_tool_call_ids`) из **удалённой** БД (фаза 5b-fix).
- data_postgres/postpatch_roles.py — патч готового `chain_features.csv` 4 колонками из `roles_v2`.
- PROJECT_MAP.md — раздел 5 обновлён: Шаги 2.5 (roles_v2), 4.5 (длинный thoughts-parquet), 5 (граф с фильтром + `--roles-from`), 5.5 (верификация).


