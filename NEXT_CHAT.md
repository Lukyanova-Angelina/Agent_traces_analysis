# NEXT_CHAT — что запустить и что отправить в новый чат

> Назначение: запустить проверку **обработки parquet и мыслей из него** (стыковка с
> `graphectory` / `taxonomy` / `cpa`), приложить результат в новый чат вместе с готовым промтом.
> Фокус: **корректная обработка parquet и мыслей**, затем **продолжение фаз**.

---

## Часть A. Скрипт проверки (запустить, вывод приложить)

Скрипт `tools/verify_parquet.py` — **read-only** (не ходит в БД, не читает `.env`,
не пишет в parquet). Он сам донастраивает окружение (интерпретатор 3.12, `PYTHONPATH`,
`libbz2`) и печатает структурированный отчёт + дублирует его в `tools/verify_report.txt`.

**Запуск (одной строкой):**
```bash
cd /home/lina/Projects/PythonProjects/Agent_traces
python tools/verify_parquet.py --limit-chains 3
```

**Если автозапуск не сработал — то же самое с явным окружением:**
```bash
cd /home/lina/Projects/PythonProjects/Agent_traces
LD_LIBRARY_PATH=/tmp/agent_traces_libs \
PYTHONPATH="$PWD/.venv/lib/python3.12/site-packages:/var/data/python/lib/python3.13/site-packages" \
/run/host/usr/bin/python3.12 tools/verify_parquet.py --limit-chains 3
```

**Что приложить в новый чат:** файл `tools/verify_report.txt` целиком
(или вывод команды — он совпадает).

Опционально (проверить мысли после перекачки v2 — см. Часть B):
```bash
python tools/verify_parquet.py \
  --thoughts data_postgres/thoughts_v2_parts/part_<timestamp>.parquet
```

---

## Часть B. Скрипты продолжения фаз (мысли v2) — запускать после проверки

Это команды из `THOUGHTS_V2_PLAN.md` (их выполняет пользователь; агент БД/tmux не трогает).
Они собирают **мысли v2** (широкий фильтр потоков: openclaw/GigaChat), чтобы выровнять
покрытие по харнесам, а затем прогоняют граф (фаза 5b).

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces/data_postgres
export CONN="postgresql://ata_logs:meow2006@localhost:5432/ata_logs_import"
PY=/run/host/usr/bin/python3.12
SITE=/home/lina/Projects/PythonProjects/Agent_traces/.venv/lib/python3.12/site-packages

# (1) тест на 100 цепочках (безопасно, в /tmp)
mkdir -p /tmp/thoughts_v2_smoke
PYTHONPATH="$SITE" "$PY" download_thoughts_v2.py --conn "$CONN" --limit 100 \
  --in-parquet features_compact_all.parquet --out-dir /tmp/thoughts_v2_smoke \
  --done-file /tmp/thoughts_v2_smoke/done.txt --fail-file /tmp/thoughts_v2_smoke/failed.txt

# (2) полная перекачка (в tmux; resume по thoughts_v2_done.txt; ориентир 17 857)
tmux new -s thoughts_v2
PYTHONPATH="$SITE" "$PY" -u download_thoughts_v2.py --conn "$CONN" 2>&1 | tee thoughts_v2.log

# (3) merge в один parquet
cd /home/lina/Projects/PythonProjects/Agent_traces
mv data_postgres/features_compact_with_thoughts.parquet \
   data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet
PYTHONPATH="$SITE" "$PY" data_postgres/merge_thoughts_v2.py \
  --base data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet \
  --parts-dir data_postgres/thoughts_v2_parts \
  --out data_postgres/features_compact_with_thoughts_v2.parquet
```

> ⚠️ Для прогона графа (5b) по мыслям v2 смотри формат: `graphectory_pipeline.py --thoughts-from`
> ожидает parquet с колонкой `content` (набор `thoughts_v2_parts/*.parquet`), а НЕ merge-файл
> `features_compact_with_thoughts_v2.parquet` (там колонки `thoughts_json`/`n_thoughts`).
> Это один из пунктов, который нужно уточнить в новом чате.

---

## Часть C. ПРОМТ для нового чата (скопируй целиком вместе с отчётом)

См. отдельный блок ниже в этом файле (fenced-блок `text`) — скопируй его целиком
и замени `<ВСТАВЬ СЮДА ...>` на содержимое `tools/verify_report.txt`.

```text
Контекст проекта. Репозиторий: /home/lina/Projects/PythonProjects/Agent_traces.
Классификация трейсов LLM-агентов бенчмарка SberAgentTaskArena (задачи XLSX/DOCX):
по цепочке действий отличаем связку harness × model. Пайплайн:
taxonomy.py → graphectory_pipeline.py → build_features.py → train.py.
Вспомогательные: parquet_source.py (слой чтения parquet), cpa_full.py (пилот CPA).
Источник данных переезжает с PostgreSQL на parquet (фаза 5a):
  - data_postgres/features_compact_all.parquet  (действия+метаданные, 17 857×20)
  - мысли — отдельный parquet (v1: data_postgres/features_thoughts.parquet, 27 812 строк)
Актуальный статус — в STATE.md; карта проекта — PROJECT_MAP.md.

Фокус этого чата: КОРРЕКТНАЯ ОБРАБОТКА PARQUET и МЫСЕЙ ИЗ НЕГО — чтобы признаки
СТЫКОВАЛИСЬ с graphectory (граф), taxonomy (действия+мысли) и cpa (эпизоды),
после чего продолжаем фазы (5b → перезагрузка БД → переобучение → 4c).

Я приложил(а) вывод read-only проверки tools/verify_parquet.py (файл
tools/verify_report.txt). Эта проверка уже использует РЕАЛЬНЫЕ функции проекта
(parquet_source.*, taxonomy.*, graphectory.build_graph/extract_metrics) без БД.

Что от тебя нужно:
1. Разбери отчёт проверки: подтверди/опровергни корректность чтения parquet
   (действия/мысли/метаданные) и стыковку признаков между модулями.
2. Обрати внимание на найденные расхождения (уже видно в отчёте):
   - в taxonomy НЕТ адаптера thoughts-from-parquet (run_thoughts_pipeline_from_df):
     мысли из parquet идут в признаки ТОЛЬКО через graphectory._thought_type_of,
     минуя taxonomy.run_thoughts_pipeline — оцени риск расхождения и предложи решение;
   - cpa_full тянет действия из БД (v_agent_trace_actions), из parquet берёт только
     метаданные chain_features.csv — предложи, как приземлить cpa на parquet;
   - load_thoughts_df подставляет дефолты (stream_kind='tool_trace', role='assistant',
     step_index=None) — проверь, что это верно для выгрузки v2 (где stream_kind реальный);
   - покрытие мыслями по harness сильно неоднородно (разброс ~93 п.п.) — как это влияет
     на признаки n_*_thoughts и что делать (Option A «только цепочки с мыслями» и т.п.).
3. Предложи конкретный план правок (какие файлы/функции), чтобы parquet-путь и мысли
   были корректны и согласованы с taxonomy/graphectory/cpa, и чтобы корректно прогнать
   фазу 5b (граф на расширенных мыслях v2).
4. Уточни формат входа для graphectory --thoughts-from в parquet-режиме (колонка content)
   и как подавать мысли v2 (parts/*.parquet vs merge-файл).
5. Затем распиши шаги продолжения фаз (5b → reload БД → переобучение train.py → фаза 4c)
   с командами и местами, где нужен запуск пользователем.

Ограничения проекта (соблюдай):
- .clinerules: не читать дампы/CSV напрямую; данные — из БД или parquet;
  для схемы БД — MCP-PostgreSQL.
- Коммиты делает пользователь (агент не коммитит).
- БД/psql/tmux агент не запускает — команды даёт пользователю.
- Read-only: без изменения файлов там, где это не требуется задачей.

Прилагаю вывод tools/verify_report.txt:
<ВСТАВЬ СЮДА СОДЕРЖИМОЕ tools/verify_report.txt>
```
