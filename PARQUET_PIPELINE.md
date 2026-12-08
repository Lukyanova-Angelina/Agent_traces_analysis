# PARQUET_PIPELINE — pipeline на parquet-источниках (фаза 5a)

Как прогнать пайплайн (`taxonomy` → `graphectory` → `build_features`) на parquet-файлах
вместо БД/CSV. Код подготовлен в фазе 5a и **проверен на smoke** (см. раздел 6).
Полный прогон на 17 857 строк и обучение моделей в фазе 5a **НЕ выполнялись**.

## 1. Входные форматы

### 1.1. `actions`-parquet — `data_postgres/features_compact_all.parquet`

17 857 × 20. Колонки: `chain_attempt_id, actions_json, n_actions, has_actions,
valid_for_scoring, harness, model_identifier, status, full_pass, task_score,
chain_completed_fraction, expected_step_count, completed_step_count,
end_to_end_seconds, input_tokens, output_tokens, total_tokens, is_canary,
dataset_family, dataset_task_id`.

* `actions_json` — `large_string`, JSON-список действий (до 226 МБ на значение).
  Структура ключей — см. `ACTIONS_JSON_SCHEMA.md`.
* `full_pass`, `valid_for_scoring`, `is_canary` — строки `'t'`/`'f'`.
* `load_metadata_df` читает все колонки, кроме `actions_json`, и конвертирует
  `full_pass` в `bool`/`None`.

### 1.2. `thoughts`-parquet (`data_postgres/features_thoughts.parquet`; собран 2026-12-09)

Ожидаемые колонки (ТЗ): `chain_attempt_id, step_attempt_id, step_index,
event_order, stream_kind, role, content`.

Фактический генератор `data_postgres/download_thoughts.py` пишет схему:
`chain_attempt_id, step_attempt_id, trace_stream_id, event_order, content,
tool_call_id` — **без `role` / `step_index` / `stream_kind`** (он фильтрует
`event_type='output' AND stream_kind='tool_trace'`, берёт `content #>> '{}'`).
Готовый файл: **27 812 строк, 6 колонок, 8 345 попыток с мыслями**; `tool_call_id`
**везде NULL**, `content` — реальные тексты ассистента («I'll start by inspecting…»),
то есть это именно мысли → дефолт `role='assistant'` корректен.

`parquet_source.load_thoughts_df` переименовывает `content` → `content_json` и
добивает отсутствующие колонки значениями по умолчанию (`role='assistant'`,
`stream_kind='tool_trace'`, `step_index=None`), **печатая предупреждение** о каждом
дефолте. `content` — str или jsonb-dict/list; текст извлекается `taxonomy._extract_text`.

## 2. Примеры запуска

Все команды — из корня репозитория. В окружении фазы 5a рабочий интерпретатор —
`PYTHONPATH=.venv/lib/python3.12/site-packages /run/host/usr/bin/python3.12`
(в `.venv` Python-симлинк указывал на другую версию; pyarrow/pandas лежат в
`.venv/lib/python3.12/site-packages`). Для импорта `graphectory_pipeline` нужны
`networkx`/`sqlalchemy`/`dotenv` (достаточно `sys.path`), а `bz2` — `libbz2.so.1.0`.

### 2.1. Действия → `actions_with_taxonomy.csv`

```python
import sys; sys.path.insert(0, "src/agent_traces")
import parquet_source, taxonomy

actions = parquet_source.load_actions_df(
    "data_postgres/features_compact_all.parquet",
    chain_ids=["<chain_attempt_id>", ...],   # опционально (для смоука)
)
taxonomy.run_actions_pipeline_from_df(actions, "CSV/actions_with_taxonomy.csv")
```

SQL-путь `taxonomy.run_actions_pipeline()` не тронут.

### 2.2. Граф → `chain_features.csv`

```bash
python src/agent_traces/graphectory_pipeline.py \
  --actions-from  data_postgres/features_compact_all.parquet \
  --thoughts-from data_postgres/features_thoughts.parquet \
  --metadata-from data_postgres/features_compact_all.parquet \
  --limit-chains 3 \
  --out /tmp/chain_features_smoke.csv \
  --skips-out /tmp/graph_skips.csv \
  --overwrite
```

Флаги фазы 5a:

* `--actions-from <parquet>` — действия из parquet (иначе из БД);
* `--thoughts-from <parquet>` — full_rows из parquet (**обязателен** в parquet-режиме);
* `--metadata-from <parquet>` — `chains_df` из parquet;
* `--limit-chains <N>` — ограничить число chains (смоук).

При `--actions-from`/`--thoughts-from`/`--metadata-from` SQL/БД **не используются**.
Если `--thoughts-from` не задан — **СТОП** (`exit 1`): без мыслей все `n_*_thoughts`
= `None` и признаки вырождаются.

### 2.3. Признаки → `features.parquet`

```bash
python src/agent_traces/build_features.py \
  --chain-features chain_features.csv \
  --actions CSV/actions_with_taxonomy.csv \
  --metadata-from data_postgres/features_compact_all.parquet \
  --out /tmp/features_smoke.parquet \
  --report /tmp/PHASE4A_smoke.md
```

* `--chain-features <path>` — граф-признаки (default `chain_features.csv`);
  `--chains` оставлен как deprecated-alias;
* `--metadata-from <parquet>` — `dataset_task_id`/`is_canary` берутся из parquet
  (приоритет над `chain_features`, если там колонок нет);
* `full_pass` из строк `'t'`/`'f'` конвертируется в `bool`/`None`;
* в отчёт добавлены: строка `harness=unknown: N строк (X%) — оставить как класс`
  и таблица покрытия `MODEL_FAMILY_RULES` (model_identifier | model_family | source).

**⛔ Не перезаписывать `data/processed/features_baseline_4b.parquet`.** Дефолтный
`--out` — `data/processed/features.parquet`; для smoke указывайте `/tmp/...`.

## 3. Известные ограничения

* **Крупные строки / row group.** `actions_json` до 226 МБ, row group ≈ 2 000 строк
  (≈2 ГБ). pyarrow материализует колонку целиком на row group: пиковая память ≈
  размер одного row group, а «построчность» — только на уровне уже распарсенных
  строк. `load_actions_df(..., chain_ids=...)` читает только row group, содержащие
  нужные попытки (иначе — все).
* **`unknown` harness.** `harness='unknown'` (1 441 строка) — **не фильтруется**,
  остаётся классом (`build_features` пишет это в отчёт).
* **Нет thoughts в actions-only parquet.** Из `features_compact_all.parquet`
  thought-фичи (`n_*_thoughts`, `xepv_*`) не восстановимы — нужен отдельный
  thoughts-parquet; поэтому `--thoughts-from` обязателен.
* **Дефолты thoughts.** Если в thoughts-parquet нет `role`/`stream_kind`/`step_index`
  (текущий `download_thoughts.py`), подставляются `assistant`/`tool_trace`/`None`
  с предупреждением. Это влияет на разбиение thoughts vs tool-results.
* **`step_index` отсутствует** в действиях → `None`. `n_parallel_blocks` и
  `n_step_switches` (в БД считаются по `step_index`) могут отличаться от SQL-прогона.
* **`event_order`** = позиционный индекс (ТЗ), а не внутрипоточный `event_id`.

## 4. Как проверить `graph_skips.csv` после прогона

Файл (default `data/processed/graph_skips.csv`, или `--skips-out`) **перезаписывается**
каждый прогон и всегда имеет заголовок `chain_attempt_id, error_type,
error_message, occurred_at`. Цепочки с исключением в граф не попадают в
`chain_features.csv`, но видны здесь.

```bash
# сколько строк пропущено и по каким типам ошибок
wc -l data/processed/graph_skips.csv
cut -d, -f2 data/processed/graph_skips.csv | tail -n +2 | sort | uniq -c | sort -rn

# итоговая сводка печатается в stdout:
#   [skips] total_chains_in=... written=... skipped=... empty=... skip_reasons=[...]
```

Пустой файл (только заголовок) = пропусков нет.

## 5. Что НЕ делалось (границы фазы 5a)

Полный прогон на 17 857, обучение моделей, коммит, чтение БД/`.env`,
перезапись `features_baseline_4b.parquet`, чтение `actions_json` > 5 строк.

## 6. Smoke-результаты фазы 5a

* unit-тесты `tests/test_parquet_source.py` — **11 passed, 0 failed**;
* smoke `parse_actions_json` на 3 реальных строках (1/20/2615 действий) —
  DataFrame 2 636 × 13, непустые `action`/`arguments`/`event_order`;
* parquet-CLI `graphectory_pipeline.py` (микро-parquet) — **2 chains × 72 колонки**,
  `n_thoughts=2` (планирование/завершение учтены);
* STOP-гард (`--actions-from` без `--thoughts-from`) — `exit 1`;
* покрытие `MODEL_FAMILY_RULES`: **21 из 24** (3 unknown: `google/gemini-2.5-flash-lite`,
  `google/gemma-3-4b-it`, `openrouter/auto`; порог «>3» не превышен);
* **Шаг 5 (`--limit-chains 3`) — ВЫПОЛНЕН на реальных данных.** После завершения
  загрузки `features_thoughts.parquet` прогон `--metadata-from features_compact_all.parquet
  --thoughts-from features_thoughts.parquet --actions-from <parquet> --limit-chains 3`
  дал **3 строки × 72 колонки**, 0 пропусков: `direct_mcp` `n_thoughts=12` (planning=12),
  `opencode` `n_thoughts=2` (planning=1, completion=1), `openclaw` `n_thoughts=0`.
  **Действия** взяты из byte-identical per-chain источников `missing_parts/<id>.jsonl.gz`
  (== `actions_json`), чтобы не читать реальный `actions_json` (лимит ≤5 строк).
  Вариант «строго по ТЗ» (`--actions-from features_compact_all.parquet`) читает один
  row group (~2.2 ГБ / ~2000 строк) — запускать вручную при необходимости.

