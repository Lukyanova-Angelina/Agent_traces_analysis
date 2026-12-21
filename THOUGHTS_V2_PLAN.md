# THOUGHTS_V2_PLAN — команды для запуска (фаза T1)

Все команды ниже выполняет **пользователь** (агент их не запускал: БД/psql/tmux вне
доступа). Окружение: рабочий интерпретатор с pyarrow —
`PYTHONPATH=<repo>/.venv/lib/python3.12/site-packages /run/host/usr/bin/python3.12`
(в `.venv/bin/python` pyarrow нет — он там 3.13). Если `psql`/`tmux` не в `PATH`:
`psql` → `/run/host/usr/lib/postgresql/18/bin/psql`, `tmux` → `/run/host/usr/bin/tmux`.

Алиасы для краткости:

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces/data_postgres
export CONN="postgresql://ata_logs:meow2006@localhost:5432/ata_logs_import"  # как в download_thoughts.py
PY=/run/host/usr/bin/python3.12
SITE=/home/lina/Projects/PythonProjects/Agent_traces/.venv/lib/python3.12/site-packages
```

---

## (a) Проверка thinking у chain `000aef48-d9f7-5677-843f-0b1ae1347df0`

Сначала — распределение event_type/role/stream_kind по цепочке (есть ли вообще
`thinking` и насколько он осмысленный):

```bash
psql "$CONN" -v ON_ERROR_STOP=1 -c "SET statement_timeout='180s'" -c "
SELECT event_type, role, stream_kind, count(*) AS n,
       count(*) FILTER (WHERE content IS NOT NULL
                          AND length(trim(content #>> '{}')) > 2) AS n_text
FROM v_agent_trace_full
WHERE chain_attempt_id = '000aef48-d9f7-5677-843f-0b1ae1347df0'
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3;"
```

Примеры `thinking` (LIMIT 3):

```bash
psql "$CONN" -v ON_ERROR_STOP=1 -c "SET statement_timeout='180s'" -c "
SELECT event_type, stream_kind, event_order,
       left(content #>> '{}', 300) AS sample
FROM v_agent_trace_full
WHERE chain_attempt_id = '000aef48-d9f7-5677-843f-0b1ae1347df0'
  AND event_type = 'thinking'
ORDER BY event_order
LIMIT 3;"
```

**Решение:** если `thinking` содержателен → гоним полную выкачку с
`--include-thinking`; если пусто/мусор → без флага (по умолчанию).

---

## (a2) Заголовки `output` на `event_order=0` (промт vs мысль) — находка T1b

По T1b выяснилось, что на `event_order=0` строка `output`/`native` — это **промт
задачи** (`[Previous task context] ... [Current task] ...`), а не мысль модели. Чтобы
убедиться, что префикс `[Previous task context]` регулярен (и правило
`NOT LIKE '[Previous task context]%'` в `download_thoughts_v2.py` не режет мысли), —
смотрим заголовки `output` на `event_order=0` по 30 цепочкам из `v_chain_attempts`:

```bash
psql "$CONN" -v ON_ERROR_STOP=1 -c "SET statement_timeout='180s'" -c "
SELECT t.stream_kind,
       left(t.content #>> '{}', 30) AS head,
       count(*) AS n
FROM v_agent_trace_full t
WHERE t.event_type = 'output'
  AND t.event_order = 0
  AND t.chain_attempt_id IN (
      SELECT chain_attempt_id FROM v_chain_attempts
      ORDER BY chain_attempt_id LIMIT 30
  )
GROUP BY 1, 2
ORDER BY 1, n DESC;"
```

Ожидание: почти все `head` = `[Previous task context] ...` (промт задачи, одинаковый
для харнеса). Если попадаются иные заголовки — проверить, не отсекаем ли мы полезное
(правило — `content #>> '{}' NOT LIKE '[Previous task context]%'` в `download_thoughts_v2.py`,
лог-строки `timestamp=...` при этом остаются и фильтруются как шум в `merge_thoughts_v2.py`).

---

## (b) Тест `--limit 100` в отдельной папке (без БД-риска для prod-частей)

```bash
mkdir -p /tmp/thoughts_v2_smoke
PYTHONPATH="$SITE" "$PY" download_thoughts_v2.py \
  --conn "$CONN" --limit 100 \
  --in-parquet features_compact_all.parquet \
  --out-dir /tmp/thoughts_v2_smoke \
  --done-file /tmp/thoughts_v2_smoke/done.txt \
  --fail-file /tmp/thoughts_v2_smoke/failed.txt
```

Проверка результата (покрытие по event_type/stream_kind):

```bash
PYTHONPATH="$SITE" "$PY" - <<'PY'
import collections, glob
import pyarrow.parquet as pq
paths = sorted(glob.glob('/tmp/thoughts_v2_smoke/part_*.parquet'))
t = pq.read_table(paths)
print('rows', t.num_rows, 'cols', t.column_names)
print('event_type :', collections.Counter(t.column('event_type').to_pylist()))
print('stream_kind:', collections.Counter(t.column('stream_kind').to_pylist()))
print('chains     :', len(set(t.column('chain_attempt_id').to_pylist())))
PY
```

Ожидание: появились `message`/`native` (openclaw/GigaChat) и
`opencode.message.completed` — их не было в v1. Кол-во строк на цепочку должно
быть ≥, чем у v1-выгрузки.

---

## (c) Полная перекачка в tmux

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces/data_postgres
tmux new -s thoughts_v2
# внутри сессии:
export CONN="postgresql://ata_logs:meow2006@localhost:5432/ata_logs_import"
SITE=/home/lina/Projects/PythonProjects/Agent_traces/.venv/lib/python3.12/site-packages
PY=/run/host/usr/bin/python3.12
mkdir -p thoughts_v2_parts
PYTHONPATH="$SITE" "$PY" -u download_thoughts_v2.py --conn "$CONN" \
  2>&1 | tee thoughts_v2.log
# (если в (a) решили, что thinking нужен — добавьте --include-thinking)
# detach: Ctrl-b, затем d
```

Мониторинг: `tail -f thoughts_v2.log`; прогресс — по `thoughts_v2_done.txt`
(`wc -l`) от 17 857. Повторный запуск той же команды (после обрыва) **продолжит**
с места остановки: готовые батчи в `thoughts_v2_done.txt` пропускаются; новые
строки дописываются в новый `part_<timestamp>.parquet`. При таймауте батч
рекурсивно делится; полностью упавшие id попадут в `thoughts_v2_failed.txt`.

---

## (d) Сборка `features_compact_with_thoughts_v2.parquet`

Один раз переименовать текущий v1-снимок (он и есть «tool_trace only»):

```bash
cd /home/lina/Projects/PythonProjects/Agent_traces
mv data_postgres/features_compact_with_thoughts.parquet \
   data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet
```

Затем merge (только parquet, chunked):

```bash
PYTHONPATH="$SITE" "$PY" data_postgres/merge_thoughts_v2.py \
  --base data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet \
  --parts-dir data_postgres/thoughts_v2_parts \
  --out data_postgres/features_compact_with_thoughts_v2.parquet
```

Скрипт печатает `sum n_thoughts / n_thoughts_clean / n_noise` и суммы
`n_thoughts_source_*`. **Ориентир:** `sum n_thoughts` должен вырасти относительно
v1 (27 812) — за счёт `message`/`opencode.message.completed`. `n_thoughts_clean`
считается «старой» очисткой (`is_noise`), поэтому сопоставим с v1.

---

## Что агент сделал без БД (для сверки)

* `py_compile` обоих скриптов — OK;
* `build_sql(...)` на тестовых id — см. `STATE.md`/отчёт (SQL выведен текстом);
* реконструкция «шума» v1 из `features_compact_with_thoughts.parquet`: фильтр
  `raw минус is_noise` дал **ровно** `thoughts_clean_json` — **0 расхождений из 17 857**.
