# PROJECT_MAP — карта проекта Agent Traces

> Единый файл-навигатор. Если «запуталась в файлах и чатах» — читай по порядку сверху вниз.
> Источник актуального статуса — **`STATE.md`** (обновлён 2026-12-09). Этот файл — «оглавление» проекта.
> Составлен по состоянию репозитория на 2026-12-09.

---

## 0. TL;DR — если есть 30 секунд

- **Цель:** по поведению агента (цепочке действий = одной «попытке») отличать связку **`модель × харнесс`**.
- **Данные:** PostgreSQL, база `ata_logs_import` (подключение в `.env` → `ATA_DB_URL`). Сейчас идёт **переезд источника на parquet**.
- **Код:** `src/agent_traces/` — 4 шага пайплайна (`taxonomy` → `graphectory` → `build_features` → `train`) + вспомогательные `cpa_full.py`, `parquet_source.py`.
- **Где я сейчас:** сделаны фазы **5a** (parquet-пайплайн, код готов), **T1b** (скрипты мыслей v2) и **5b-fix** (фильтр `valid_for_scoring`, скрипт ролей, восстановление 4 колонок — код + смоук). **Работа встала на том, что нужно запустить скрипты из раздела 5** (мысли v2 + роли v2 из удалённой БД).
- **Читать прямо сейчас:** **раздел 5** (что запустить) + **`THOUGHTS_V2_PLAN.md`**.

---

## 1. Что за проект

Исследование по **классификации трейсов LLM-агентов** бенчмарка **SberAgentTaskArena** (задачи по обработке файлов `.xlsx` / `.docx`; PowerPoint — позже).

- Объект классификации — **вся цепочка действий** (попытка), а не отдельное событие.
- Классификационная метка — **связка `harness × model`** (плюс отдельно рассматриваются цели `harness` и `model_family`).
- Харнессы (среды): `opencode`, `hermes`, `openclaw`, `ouroboros`, `direct_mcp` (+ `unknown`).
- Модели: GigaChat, GLM (`z-ai/glm-*`), Kimi, DeepSeek, Qwen, stealth (`stealth/ox-alpha`) и др.
- Текст задач и контекст в классификации **не используются** — только трейсы (действия, мысли, результаты).

Три «формализации» цепочки (источники признаков):
1. **Таксономия** (действия + мысли) — `taxonomy.py`.
2. **Граф** поведения — `graphectory_pipeline.py` (идея из arXiv:2512.02393).
3. **CPA** — процедурная разметка эпизодов — `cpa_full.py` (пилот, отдельная ветка).

План самого классификатора (группы признаков T/X/G/P, late fusion) — `classification/classification.md`.

---

## 2. Пайплайн (4 шага) + код

```
   БД / parquet                  таксономия              граф                 датасет            модели
 ┌──────────────┐   ┌───────────────────────────┐  ┌──────────────┐  ┌────────────────┐  ┌──────────┐
 │ v_chain_...  │→  │ taxonomy.py               │→ │ graphectory  │→ │ build_features │→ │ train.py │
 │ v_agent_...  │   │ actions + thoughts        │  │ _pipeline.py │  │ .py            │  │ LR+LGBM  │
 └──────────────┘   └───────────────────────────┘  └──────────────┘  └────────────────┘  └──────────┘
   actions_with_taxonomy.csv   chain_features.csv        features.parquet      reports/4b/
   thoughts_with_taxonomy.csv                                              models/4b/
```

| Шаг | Модуль | Что делает | Выход |
|---|---|---|---|
| 1 | `src/agent_traces/taxonomy.py` | Разметка **действий** (Act-ONOMY: `actonomy`+`subaction`+`coala`) и **мыслей** ассистента (rule-based: Reflecting / Planning / Reasoning / Completion / Verification / Other / Empty) | `CSV/actions_with_taxonomy.csv`, `thoughts_with_taxonomy.csv` |
| 2 | `src/agent_traces/graphectory_pipeline.py` | Граф на каждую попытку (`networkx.MultiDiGraph`); ~72 признака: размер/состав, статусы, повторы, структура, XEPV-группы, мысли, исход | `chain_features.csv` |
| 3 | `src/agent_traces/build_features.py` | Единый датасет: граф + агрегаты таксономии + метка `bundle` (=`harness×model`), `model_family` | `data/processed/features.parquet` (4a: 4127×128; канон 4d — `features_v3.parquet` 7542×124) |
| 4 | `src/agent_traces/train.py` | CV (`StratifiedGroupKFold`), LR + LightGBM, метрики / confusion / importance | `reports/4b/`, `models/4b/` |
| доп | `src/agent_traces/cpa_full.py` | CPA-разметка эпизодов (пилот) | `cpa_*.csv` / `cpa_proposals.jsonl` |
| доп | `src/agent_traces/parquet_source.py` | Слой чтения parquet вместо БД (фаза 5a) | — |

> **Канон (актуально, прогон 4d):** `data/processed/features_v3.parquet` (7542 попытки, X = 124); честный групповой split по `dataset_task_id` (556 групп). macro-F1 (LGBM): `harness` **0.975**, `bundle` **0.918**, `model_family` **0.734**. Всё ниже с числами 4a/4b — история.

**Результаты baseline (историческая фаза 4b, macro-F1, LGBM):** `harness` ≈ **0.99**, `bundle` ≈ **0.93**, `model_family` ≈ **0.75**.
Главный разделяющий сигнал — **харнесс**; добавление модели внутри харнесса качество снижает.

---

## 3. Источник данных: БД vs parquet

Проект переезжает с БД/CSV на **parquet-файлы** (фаза 5a):

| Что | Где лежит | Размер / объём |
|---|---|---|
| Действия + метаданные (action-only) | `data_postgres/features_compact_all.parquet` | 17 857 × 20; `actions_json` до 226 МБ/строку |
| Мысли (v1, tool_trace only) | `data_postgres/features_thoughts.parquet` | 27 812 строк / 8 345 попыток |
| Снимок v1 с мыслями | `data_postgres/features_compact_with_thoughts.parquet` | — |

Схема `actions_json` и соответствие полей БД ↔ parquet — `ACTIONS_JSON_SCHEMA.md`. Recon — `RECON_features_compact_all.md`.
Как запускать пайплайн на parquet — `PARQUET_PIPELINE.md`.

> ⚠️ **Ограничение:** `actions_json` большие (row group ≈ 2 ГБ). Для смоука использовать `--limit-chains N` или per-chain источники `data_postgres/missing_parts/<id>.jsonl.gz` (байт-в-байт совпадают с `actions_json`).

---

## 4. Где я сейчас (текущая фаза)

> ⚠️ **Исторический раздел (состояние на момент pre-5b).** Актуальный канон — прогон **4d** (см. §2); после этого прошли фазы 4c/4d/5a/5c/5d и шаг 5f (слайды/доки). Достоверные текущие числа — в `PHASE4D_REPORT.md` и `DOCS_Project/`.

По `STATE.md`:

- **Текущая фаза — pre-5b fixes (задача 5b-fix):** пара мелких правок, чтобы прогон 5b был
  сравним с `baseline_4b`:
  (1) `graphectory_pipeline.py` — флаг `--no-filter-valid` + фильтр `valid_for_scoring` в
  parquet-режиме **по умолчанию** (лог `17857 -> 9791`);
  (2) новый `data_postgres/download_roles_v2.py` — агрегаты ролей из **удалённой** БД;
  (3) восстановление 4 вырожденных колонок X (`n_results`, `n_user_messages`,
  `n_actions_without_result`, `frac_actions_without_result`) — флагом `--roles-from` в графе,
  standalone-скриптом `data_postgres/postpatch_roles.py` и (диагностика) в `merge_thoughts_v2.py`.
  Статус: **completed (код + смоук; БД/psql/tmux не запускались)**.
- **Последняя проверенная крупная фаза — 5a:** код пайплайна готов читать parquet вместо БД; тесты `tests/test_parquet_source.py` — 11 passed; смоук на 3 реальных строках прошёл.
- **Артефакты baseline (`data/processed/features.parquet`, `reports/4b/`, `models/4b/`) несравнимы с новым прогоном** — из-за унификации порога «осмысленности» и дедупа мыслей. При перезагрузке данных их сначала переименовать в `*_baseline_4b` (копии уже лежат в `reports/4b_baseline/` и `models/4b_baseline/`).

---

## 5. 🔴 СКРИПТЫ, КОТОРЫЕ НУЖНО ЗАПУСТИТЬ

> Агент **не запускал** БД/psql/tmux — всё ниже выполняет пользователь.
> Полный контекст и «ожидаемый результат» — в **`THOUGHTS_V2_PLAN.md`**.

**Окружение (из `THOUGHTS_V2_PLAN.md`, важные нюансы):**
`pyarrow`/`pandas` лежат в `.venv/lib/python3.12/site-packages`, а системный `python3.12` — вне venv. Если `psql`/`tmux` не в `PATH` — использовать `/run/host/usr/lib/postgresql/18/bin/psql` и `/run/host/usr/bin/tmux`.

### Шаг 0 — перейти в каталог и задать алиасы
```bash
cd /home/lina/Projects/PythonProjects/Agent_traces/data_postgres
# локальная БД (старый снимок, ~4 127 цепочек)
export CONN="postgresql://ata_logs:meow2006@localhost:5432/ata_logs_import"
# УДАЛЁННАЯ БД (17 857 цепочек; где есть 13 730 «новых») — для ролей И мыслей:
export CONN_ROLES="host=pg-ata.humaneconomy.ru port=443 dbname=ata_logs user=ata_external_read sslmode=verify-full sslrootcert=./pg-ata-ca.pem"
PY=/run/host/usr/bin/python3.12
SITE=/home/lina/Projects/PythonProjects/Agent_traces/.venv/lib/python3.12/site-packages
```

> ⚠️ **Важно (открытый вопрос).** `features_compact_all.parquet` (17 857) собран из
> **удалённой** БД, поэтому и мысли (`download_thoughts_v2.py`), и роли
> (`download_roles_v2.py`) должны тянуться из **неё же** — иначе покрытие ограничится
> 4 127 локальными цепочками. В `THOUGHTS_V2_PLAN.md` пока указана локальная `CONN` —
> уточнить перед полным прогоном.

### Шаг 1 — диагностика (убедиться, что фильтры корректны)
Проверить распределение `event_type/role/stream_kind` и заголовки `output@event_order=0` по нужной цепочке.
SQL-команды — в **`THOUGHTS_V2_PLAN.md`, разделы (a) и (a2)**.

### Шаг 2 — тест `--limit 100` (безопасно, в /tmp)
```bash
mkdir -p /tmp/thoughts_v2_smoke
PYTHONPATH="$SITE" "$PY" download_thoughts_v2.py \
  --conn "$CONN" --limit 100 \
  --in-parquet features_compact_all.parquet \
  --out-dir /tmp/thoughts_v2_smoke \
  --done-file /tmp/thoughts_v2_smoke/done.txt \
  --fail-file /tmp/thoughts_v2_smoke/failed.txt
```
Проверка результата (раздел (b) `THOUGHTS_V2_PLAN.md`): появились `message`/`native` (openclaw/GigaChat), которых не было в v1.

### Шаг 2.5 — 🆕 `download_roles_v2.py`: смоук + полная выгрузка ролей (из УДАЛЁННОЙ БД)
Восстанавливает 4 вырожденные колонки X (`n_results`, `n_user_messages`,
`n_actions_without_result`, `frac_actions_without_result`). Качается **из удалённой БД**
(локальная — старый снимок). Смоук (`--limit 100`):
```bash
PGPASSWORD=<pass_ata_external_read> python download_roles_v2.py --conn "$CONN_ROLES" --limit 100 \
  --out /tmp/roles_v2_smoke.parquet \
  --done-file /tmp/roles_v2_smoke_done.txt --fail-file /tmp/roles_v2_smoke_failed.txt
# проверка: часть цепочек должна иметь n_results>0:
python - <<'PY'
import pyarrow.parquet as pq
t = pq.read_table('/tmp/roles_v2_smoke.parquet')
import statistics
n = t.column('n_results').to_pylist()
print('rows', t.num_rows, 'mean n_results', round(statistics.mean(n),2), '>0:', sum(1 for x in n if x>0))
PY
```
Полная выгрузка — **в отдельной tmux-сессии**, параллельно с `thoughts_v2`:
```bash
tmux new -s roles_v2
# внутри:
export CONN_ROLES="host=pg-ata.humaneconomy.ru port=443 dbname=ata_logs user=ata_external_read sslmode=verify-full sslrootcert=./pg-ata-ca.pem"
PY=/run/host/usr/bin/python3.12; SITE=/home/lina/Projects/PythonProjects/Agent_traces/.venv/lib/python3.12/site-packages
PGPASSWORD=<pass> PYTHONPATH="$SITE" "$PY" -u download_roles_v2.py --conn "$CONN_ROLES" 2>&1 | tee roles_v2.log
# detach: Ctrl-b, d.   Прогресс: wc -l roles_v2_done.txt (ориентир 17 857); out=roles_v2.parquet
```
> Схема: `chain_attempt_id, n_results, n_user_messages, result_tool_call_ids` (list<string>).
> `tool_call_id` в `actions_json` **есть** (разведка 0.2) → anti-join `n_actions_without_result`
> делается локально, отдельная колонка `action_tool_call_ids` НЕ нужна.

### Шаг 3 — полная перекачка мыслей v2 (в tmux, долго)
```bash
cd /home/lina/Projects/PythonProjects/Agent_traces/data_postgres
tmux new -s thoughts_v2
# внутри сессии:
export CONN="postgresql://ata_logs:meow2006@localhost:5432/ata_logs_import"
SITE=/home/lina/Projects/PythonProjects/Agent_traces/.venv/lib/python3.12/site-packages
PY=/run/host/usr/bin/python3.12
mkdir -p thoughts_v2_parts
PYTHONPATH="$SITE" "$PY" -u download_thoughts_v2.py --conn "$CONN" 2>&1 | tee thoughts_v2.log
# detach: Ctrl-b, затем d.   Прогресс: tail -f thoughts_v2.log; wc -l thoughts_v2_done.txt (ориентир 17 857)
```
> Повторный запуск той же команды **продолжает** с места остановки (resume по `thoughts_v2_done.txt`).

### Шаг 4 — merge wide (диагностика) + роли
```bash
cd /home/lina/Projects/PythonProjects/Agent_traces
# один раз переименовать v1-снимок:
mv data_postgres/features_compact_with_thoughts.parquet \
   data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet

PYTHONPATH="$SITE" "$PY" data_postgres/merge_thoughts_v2.py \
  --base data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet \
  --parts-dir data_postgres/thoughts_v2_parts \
  --out data_postgres/features_compact_with_thoughts_v2.parquet \
  --roles-from data_postgres/roles_v2.parquet \
  --actions-from data_postgres/features_compact_all.parquet
```
Ориентир: `sum n_thoughts` должен **вырасти** относительно v1 (27 812). `--roles-from`
(необязателен) добавляет 4 восстановленные колонки **для диагностики** — в финальный
датасет они попадают через Шаг 5, а не отсюда.

### Шаг 4.5 — 🆕 собрать ОДИН длинный `thoughts_v2_long.parquet` (из parts)
```bash
PYTHONPATH="$SITE" "$PY" - <<'PY'
import glob, pyarrow as pa, pyarrow.parquet as pq
parts = sorted(glob.glob("data_postgres/thoughts_v2_parts/part_*.parquet"))
tbl = pa.concat_tables([pq.read_table(p) for p in parts])
pq.write_table(tbl, "data_postgres/thoughts_v2_long.parquet", compression="zstd")
print("rows", tbl.num_rows, "cols", tbl.column_names)
PY
```
> `--thoughts-from` требует **один длинный parquet с колонкой `content`**. Wide-файл
> (`features_compact_with_thoughts_v2.parquet`) и каталог `parts/` НЕ принимаются.

### Шаг 5 — фаза 5b: граф (фильтр `valid_for_scoring` + восстановление ролей)
```bash
python src/agent_traces/graphectory_pipeline.py \
  --actions-from  data_postgres/features_compact_all.parquet \
  --thoughts-from data_postgres/thoughts_v2_long.parquet \
  --metadata-from data_postgres/features_compact_all.parquet \
  --roles-from    data_postgres/roles_v2.parquet \
  --out chain_features.csv \
  --skips-out data/processed/graph_skips.csv \
  --overwrite
```
> - Без `--thoughts-from` скрипт делает `exit 1` (защита от вырожденных признаков мыслей).
> - **Фильтр `valid_for_scoring` включён по умолчанию** (как в SQL-пути `CHAIN_SQL`):
>   лог `[parquet] valid_for_scoring filter: 17857 -> 9791`. Отключается `--no-filter-valid`.
> - `--roles-from` восстанавливает `n_results`/`n_user_messages`/`n_actions_without_result`/
>   `frac_actions_without_result` после прогона (`src/agent_traces/roles_patch.py`).
>   Уже готовый `chain_features.csv` можно попатчить без перегона графа:
>   `python data_postgres/postpatch_roles.py --chain-features chain_features.csv`.

### Шаг 5.5 — 🆕 верификация 4 колонок
```bash
python - <<'PY'
import pandas as pd
df = pd.read_csv("chain_features.csv")
print("rows", len(df))
for c in ["n_results","n_user_messages","n_actions_without_result","frac_actions_without_result"]:
    print(f"  {c}: mean={df[c].mean():.3f}")
PY
```
Ожидание: `n_results` mean ≈ **25–30** (baseline 27.70), `frac_actions_without_result` ≈ 0.03.
Если `n_results` ≈ 0 — роли не восстановлены (`--roles-from` не задан / `roles_v2` пуст).
Если разошлось — свериться с разведкой overlap (baseline_4b **полностью** входит в новые
данные: 4 127 / 4 127; «новых» 13 730), т.е. расхождение — не из-за потери цепочек, а из-за
семантики `count(*) FILTER role='tool'` vs графового дедупа (см. оговорку в `roles_patch.py`).

### После перезагрузки БД (~100 ГБ) — переобучение (следующая большая фаза)
1. Переименовать текущие артефакты в `*_baseline_4b` (для сравнения).
2. Перегенерировать `chain_features.csv`, `thoughts_with_taxonomy.csv`, `actions_with_taxonomy.csv`, `features.parquet`.
3. Проверить `data/processed/graph_skips.csv` (`total_chains_in/written/skipped`).
4. Переобучить: `python src/agent_traces/train.py --target all --min-class-samples-target model_family=30`.
5. Сравнить с `*_baseline_4b`.

### Прочие полезные команды (не «срочные»)
```bash
# тесты слоя parquet (без БД)
python tests/test_parquet_source.py            # или: pytest tests/test_parquet_source.py -v
# линт/формат/установка (uv)
make lint      # uv run ruff check .
make format    # uv run ruff format .
make install   # uv sync
```

---

## 6. Карта файлов — что зачем нужен

### 6.1. Код пайплайна (`src/agent_traces/`) — ЖИВОЙ
| Файл | Зачем нужен |
|---|---|
| `taxonomy.py` | Шаг 1. Разметка действий (`actonomy`+`subaction`+`coala`) и мыслей (Reflecting/Planning/Reasoning/Completion/Verification/Other/Empty). Единый источник правил для графа. |
| `graphectory_pipeline.py` | Шаг 2. Граф на попытку, ~72 признака → `chain_features.csv`. Читает и БД, и parquet. |
| `build_features.py` | Шаг 3. Сборка `features.parquet`: граф + агрегаты таксономии + `bundle` + `model_family`. |
| `train.py` | Шаг 4. CV (LR + LightGBM), метрики, confusion, importance, OOF. |
| `parquet_source.py` | Слой чтения parquet (`load_actions_df`, `load_thoughts_df`, `load_metadata_df`, `parse_actions_json`). Ключ к parquet-режиму. |
| `roles_patch.py` | 🆕 Восстановление 4 вырожденных колонок X из агрегатов `roles_v2` (используется `--roles-from` в графе и `postpatch_roles.py`). |
| `cpa_full.py` | Отдельная (пилотная) ветка CPA-разметки эпизодов. В классификатор пока не входит. |
| `experiments/00_explore.py` | Разведка БД → `experiments/run_output/explore.txt`. Вспомогательный. |
| `data/__init__.py`, `__init__.py` | Пустые пакетные файлы. |

### 6.2. README модулей (описания кода)
| Файл | Зачем нужен |
|---|---|
| `src/agent_traces/README_taxonomy.md` | Документация `taxonomy.py` (категории, правила, паттерны мыслей). |
| `src/agent_traces/README_graphtectory.md` | Документация графа: признаки, ограничения, статус «черновик». |
| `src/agent_traces/README_cpa.md` | Документация CPA-пилота. |

### 6.3. Документы-ориентиры (ЖИВЫЕ — читать эти)
| Файл | Зачем нужен |
|---|---|
| **`STATE.md`** | **Главный файл статуса.** Текущая фаза, что сделано, решения, открытые вопросы, «что дальше». Начинать навигацию всегда с него. |
| `README.md` | Краткое введение: цель, данные, компоненты, порядок работы. |
| `PROJECT_CONTEXT.md` | Полный контекст: данные, три формализации, сквозные проблемы, статус. |
| `PARQUET_PIPELINE.md` | Как запускать пайплайн на parquet (фаза 5a): форматы, команды, ограничения. |
| `THOUGHTS_V2_PLAN.md` | **Команды для тебя** по выгрузке мыслей v2 (thinking-чек, `--limit 100`, полная перекачка, merge). |
| `ACTIONS_JSON_SCHEMA.md` | Справочник по структуре `actions_json` (37 ключей). |
| `RECON_features_compact_all.md` | Recon parquet-источника `features_compact_all.parquet`. |
| `classification/classification.md` | План классификатора: группы T/X/G/P, масштабирование, late fusion, метрики. |
| `AGENT_PROMT.md` | Промт-задание для агента (как проводить ревью проекта). |
| `MERGE_PLAN.md`, `CLEANUP_PLAN.md`, `BASELINE_PLAN.md` | Планы фаз 2 (слияние/очистка) и baseline. Актуальны частично. |

### 6.4. Отчёты прошлых фаз (АРХИВ — по необходимости)
| Файл | Что внутри |
|---|---|
| `AUDIT_REPORT.md` | Аудит репо: дубли, битые/мусорные скрипты, карта. Фаза 1. |
| `PHASE3_REVIEW.md` | Ревью фазы 3 (двойной порог, дедуп, skip цепочки). Крупный. |
| `PHASE4A_REPORT.md` | Отчёт фазы 4a (сборка датасета, верификация). |
| `PHASE4B_REPORT.md` | Отчёт фазы 4b (обучение, метрики, confusion, ограничения). |
| `THOUGHTS_VERIFICATION.md` | Верификация логики мыслей. |
| `GIGACHAT_THOUGHTS_CHECK.md` | Проверка покрытия мыслей GigaChat (почему падало до 45.2%). |
| `EXTRACTION_INSTRUCTIONS.md` | Как прогнать экстракцию после фиксов фазы 3. |

### 6.5. Скрипты выгрузки/сборки (`data_postgres/`)
| Файл | Зачем нужен | Запускать? |
|---|---|---|
| `download_thoughts_v2.py` | Выгрузка мыслей v2 (широкий фильтр потоков). **Фаза T1/T1b.** | ✅ Шаги 2–3 |
| `download_roles_v2.py` | 🆕 Выгрузка агрегатов ролей (`n_results`, `n_user_messages`, `result_tool_call_ids`) из **удалённой** БД. **Фаза 5b-fix.** | ✅ Шаг 2.5 |
| `merge_thoughts_v2.py` | Сборка `features_compact_with_thoughts_v2.parquet` (+ опц. `--roles-from` — диагностика). | ✅ Шаг 4 |
| `postpatch_roles.py` | 🆕 Патч готового `chain_features.csv` 4 колонками из `roles_v2` (без перегона графа). | ✅ (по необходимости) |
| `download_thoughts.py` | Выгрузка мыслей v1 (tool_trace only) — старый. | ✖ |
| `assemble_actions.py`, `assemble_actions_chunked.py` | Сборка action-parquet (`features_compact_all.parquet`). | ✖ (собрано) |
| `assemble_actions_OLD.py` | Старый сборщик. | ✖ мусор |
| `benchmark_batch.py` | Бенчмарк размера батча. Вспомогательный. | ✖ |
| `pg-ata-https.py` | Доступ к БД по https. Вспомогательный. | ✖ |
| `README.txt` | Заметки по каталогу. | — |
| `chain_ids.txt`, `truly_missing.txt`, `failed_ids.txt`, `empty_parts.txt`, `thoughts_done.txt`, `thoughts_failed.txt`, `failed_hard.txt` | Списки id (done/failed/resume). | — |

### 6.6. Данные parquet/CSV (`data_postgres/`)
| Файл | Зачем нужен |
|---|---|
| `features_compact_all.parquet` | **Главный вход** (действия + метаданные, 17 857×20), ~2.4 ГБ. |
| `features_thoughts.parquet` | Мысли v1 (27 812 строк). |
| `roles_v2.parquet` | 🆕 Агрегаты ролей (`chain_attempt_id, n_results, n_user_messages, result_tool_call_ids`) из удалённой БД. |
| `thoughts_v2_long.parquet` | 🆕 Один длинный thoughts-parquet (из `thoughts_v2_parts/`) для `--thoughts-from`. |
| `features_compact_with_thoughts.parquet` | Снимок v1 (метаданные + мысли). |
| `missing_parts/<id>.jsonl.gz` | Per-chain действия (байт-в-байт = `actions_json`) — для смоука без чтения огромного parquet. |
| `features_actions_EMPTY_5253.jsonl.gz`, `features_small.jsonl.gz` | Промежуточные артефакты сборки. |
| `chain_attempts.csv`, `v_chain_attempts.csv` | Дампы метаданных попыток. |
| `*.log` (`download_thoughts.log`, `assemble_all.log`, …) | Логи запусков. |

### 6.7. Артефакты данных и моделей
| Путь | Зачем нужен |
|---|---|
| `data/processed/features.parquet` | Датасет 4a (4127×128); канон — `features_v3.parquet` (7542×124) — вход `train.py`. |
| `data/processed/features_baseline_4b.parquet` | Снимок-эталон для сравнения после перезагрузки. |
| `data/processed/graph_skips.csv` | Диагностика пропущенных графом цепочек (создаётся при первом прогоне графа с `--skips-out`; сейчас файла нет). |
| `data/raw/DATA_DICTIONARY.md` | **Словарь данных ATA PostgreSQL — источник истины по схеме.** |
| `data/raw/` (остальное) | Дамп БД, каталоги, инструкции по восстановлению, recon-документы. |
| `reports/4b/`, `reports/4b_baseline/` | Метрики/confusion/OOF/importance (gitignored). |
| `models/4b/`, `models/4b_baseline/` | Модели CV-фолдов LR/LGBM (gitignored). |
| `CSV/actions_with_taxonomy.csv` | Выход шага 1 (действия). |
| `CSV/clf_output/` | Старый вывод классификатора (predictions/confusion). |
| `thoughts_with_taxonomy.csv`, `chain_features.csv` | Рабочие выходы пайплайна в корне. |
| `*.before.csv` | Снимки «до» правок (для сравнения). |
| `cpa_*.csv`, `cpa_proposals.jsonl`, `codebook_v*.json` | Артефакты CPA-пилота. |
| `features_pilot*.csv` | Ранние пилотные признаки (устарело). |
| `3_coursework.pdf` | Курсовая работа (контекст). |

### 6.8. Прочее
| Путь | Зачем нужен |
|---|---|
| `SQL/new_categories_actions.sql` | Создаёт view `NEW_v_action_categories` (семейства инструментов). Нужный. |
| `SQL/` (остальное) | Черновые запросы (`roles.sql`, `types_of_tasks.sql`, …). |
| `docs/table_relationships.txt` | Реконструкция связей таблиц БД. |
| `tests/test_parquet_source.py` | Unit-тесты слоя parquet (без БД): `python tests/test_parquet_source.py`. |
| `notebooks/`, `configs/` | Пустые каталоги. |
| `pyproject.toml`, `uv.lock`, `Makefile`, `.python-version` | Конфиг окружения (`uv`, ruff, pytest). |
| `.env` | `ATA_DB_URL`, `CPA_*` (gitignore). |
| `.clinerules`, `.clineignore`, `.github/workflows/ci.yml` | Настройки ассистента/CI. |
| `diag.py`, `clf_run.log`, `v4_run.log` | Ранние диагностика/логи. |
| `tools/verify_parquet.py` | Read-only проверка parquet-конвейера и мыслей (стыковка с `graphectory`/`taxonomy`/`cpa`). Запуск: `python tools/verify_parquet.py`. |
| `tools/verify_report.txt` | Вывод `verify_parquet.py` (вставить в новый чат). |
| `NEXT_CHAT.md` | Что запустить + готовый промт для нового чата (фокус: parquet и мысли). |

### 6.9. ⚠️ Мусор от случайных команд (можно удалять — это оборванные shell-редиректы)
- Корень: `hold + dedup, add graph_skips diagnostics (tasks 1-3)"` — внутри man-page.
- `data_postgres/`: `,`; `ponse', 'model_bridge.response')`; `ql "$CONN" -c "`; `sage.completed','native')`; `ql "$CONN" -v ON_ERROR_STOP=1 ...`.

---

## 7. История фаз (почему столько файлов и чатов)

| Фаза | Дата | Что делали | Ключевые файлы |
|---|---|---|---|
| 1 — аудит | ~дек 3 | Карта репо, поиск дублей, битых скриптов и багов | `AUDIT_REPORT.md`, `AGENT_PROMT.md`, `PROJECT_CONTEXT.md` |
| 2 — очистка/слияние | дек 3 | Удаление дублей (`extract_traces.py`, root `taxonomy.py`, …), слияние таксономий | `CLEANUP_PLAN.md`, `MERGE_PLAN.md` |
| 3 / 3.1 / 3.1b | дек 3–4 | Фиксы мыслей: склейка блоков, категории `Completion`/`Verification`, служебные токены → `Empty`, отказы → `Other`, `confidence` | `PHASE3_REVIEW.md`, `EXTRACTION_INSTRUCTIONS.md` |
| 3.2 / 3.2b | дек 4 | Граф и таксономия — один источник (`taxonomy.py`); фикс ложного `Other` в графе | — |
| 4a | дек 4 | Сборка `features.parquet` (4127×128; канон — `features_v3.parquet` 7542×124), верификация | `PHASE4A_REPORT.md`, `build_features.py` |
| 4b | дек 4 | Обучение baseline LR + LightGBM (CV). Метрики 4b: harness 0.99 / bundle 0.93 / model_family 0.75. **Канон — 4d:** harness 0.975 / bundle 0.918 / model_family 0.734 | `PHASE4B_REPORT.md`, `train.py`, `reports/4b/`, `reports/4d/` |
| 5a | дек 9 | **Parquet-пайплайн**: код читает parquet вместо БД; новые `parquet_source.py`, флаги `--actions-from/--thoughts-from/--metadata-from` | `PARQUET_PIPELINE.md`, `ACTIONS_JSON_SCHEMA.md`, `RECON_features_compact_all.md` |
| T1 / T1b | дек 9 | **Выгрузка мыслей v2**: расширены фильтры потоков (openclaw/GigaChat), исключены промт/логи | `THOUGHTS_V2_PLAN.md`, `download_thoughts_v2.py`, `merge_thoughts_v2.py` |
| 5b-fix | дек 10 | Фильтр `valid_for_scoring` в parquet-режиме; выгрузка агрегатов ролей из **удалённой** БД; восстановление 4 колонок X | `download_roles_v2.py`, `roles_patch.py`, `postpatch_roles.py`, `graphectory_pipeline.py`, `merge_thoughts_v2.py` |

> Итог: файлы «живут» тремя слоями — код/док-ориентиры (актуальны), отчёты прошлых фаз (архив), артефакты данных (перезаписываются). Путаница — от того, что всё лежит в одном каталоге.

---

## 8. Открытые вопросы и «что дальше»

**Требуют твоего запуска (не код):** см. **раздел 5** — диагностика, `--limit 100`, полная перекачка мыслей v2, merge, прогон графа (5b).

**Открытые вопросы (из `STATE.md`):**
- `codebook_v0.5.json` — судьба не решена.
- Отложены (фаза D): `CPA/cpa_analysis.py`, `diag.py`, `experiments/00_explore.py`, `docs/table_relationships.txt`, `3_coursework.pdf`.
- Q4 (gap): нужен отдельный источник мыслей для openclaw (фикс tool_use-only закрыл ~90%).
- `is_canary` как ковариата в `chain_features.csv` пока не добавлен.
- Скрипт v1-мерджа мыслей в репо не найден — `is_noise` восстановлена из данных (0 расхождений).

**Следующие крупные шаги:**
1. Дособрать мысли v2 (раздел 5) → фаза **5b** (граф на расширенных мыслях).
2. После перезагрузки БД (~100 ГБ) → переименовать артефакты в `*_baseline_4b` → перегенерировать датасет → переобучить `train.py --target all` → сравнить.
3. Фаза **4c** (интерпретация 4b): разбор feature importance и confusion; проверка harness-специфичных артефактов.

---

## 9. Состояние git

- Текущая ветка: **`classification`** (удалённая ветка `origin/classification` синхронизирована по прошлым коммитам).
- Теги: `backup/pre-cleanup-20261203`, `phase-2-cleanup-done`, `phase-3-fixes-done`, `phase-3.2-graph-synced`.
- Последний коммит: `83566d26 feat: parquet-source pipeline (actions/thoughts/metadata) + graph_skips`.
- **Не закоммичено** (в `git status`): изменён `STATE.md`; новые `THOUGHTS_*.md`, `RECON_features_compact_all.md`, `GIGACHAT_THOUGHTS_CHECK.md`, весь каталог `data_postgres/`, мусорные файлы из 6.9. Фаза **5b-fix** добавила/изменила: `src/agent_traces/graphectory_pipeline.py`, `src/agent_traces/roles_patch.py` (новый), `data_postgres/download_roles_v2.py` (новый), `data_postgres/postpatch_roles.py` (новый), `data_postgres/merge_thoughts_v2.py`, `PROJECT_MAP.md`, `STATE.md`.
- Коммит делает **пользователь** (агент по правилам проекта коммиты не создаёт).

---

> Этот файл — навигационный. При изменении статуса работы обновляй в первую очередь **`STATE.md`**, а сюда заглядывай как в оглавление.
