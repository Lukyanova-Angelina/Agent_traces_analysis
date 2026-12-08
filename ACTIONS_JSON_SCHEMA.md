# ACTIONS_JSON_SCHEMA — структура `actions_json` (`features_compact_all.parquet`)

Справочник по колонке `actions_json` из `data_postgres/features_compact_all.parquet`
(17 857 × 20). Разведка — фаза 5a, Шаг 1. **Только чтение:** БД/`.env` не читались,
pipeline не запускался, модели не обучались, ничего не коммитилось.

## 0. Как читалась разведка (важно)

Parquet-файл содержит **9 row group по ~2 000 строк** (≈2–2.7 ГБ несжато каждый,
см. metadata). pyarrow декодирует колонку **целиком на row group**, то есть любое
чтение `actions_json` через parquet материализует ~2 000 значений за раз. Чтобы
соблюсти жёсткое ограничение фазы 5a «читать `actions_json` ≤ 5 строк за прогон»
и не выгрузить в память гигабайты, контент 3 целевых строк прочитан из **тех же
строк** в per-chain источниках `data_postgres/missing_parts/<chain_attempt_id>.jsonl.gz`.
Эти файлы — источник сборки parquet (`assemble_actions_chunked.py`):

```python
# assemble_actions_chunked.py (факт):
obj = json.load(open(f"{chain_id}.jsonl.gz"))
"actions_json": json.dumps(obj["actions"], ensure_ascii=False, separators=(",", ":"))
```

т.е. `actions_json` в parquet == `json.dumps(actions)` из соответствующего
`<chain_attempt_id>.jsonl.gz`. Идентичность проверена по числу действий:
`len(gz.actions) == n_actions(parquet)` для всех 3 строк (1 / 20 / 2615). Сама
колонка `actions_json` в parquet **не декодировалась** (см. `PARQUET_PIPELINE.md`,
раздел «Ограничения»). Единственные колонки, прочитанные из parquet целиком, —
мелкие (`chain_attempt_id`, `n_actions`, `model_identifier`, `full_pass`, …).

## 1. Целевые строки

| # | chain_attempt_id | n_actions | источник |
|---|---|---|---|
| 1 | `001a59ce-159e-5ce5-aede-cc59001f435f` | 1 | `missing_parts/001a59ce-…jsonl.gz` |
| 2 | `000a0190-9f3d-5db3-aaed-0dceaa9b0a27` | 20 | `missing_parts/000a0190-…jsonl.gz` |
| 3 | `a1673180-2f45-5ac9-831f-c88ad16919c4` | 2615 (максимум по файлу) | `missing_parts/a1673180-…jsonl.gz` |

## 2. Тип и верхний уровень

* `actions_json` в parquet — **`large_string`** (VARCHAR). В pandas — `str`.
* После `json.loads` → **`list[dict]`** (список действий). `None`/`'[]'`/пустая
  строка → `[]`. `dict` (не в этих данных) трактуется как одно действие либо
  берётся `.get("actions")`, если это список (см. `parquet_source.parse_actions_json`).
* Элемент списка — `dict`; вложенность 2-го уровня только в `arguments` (значения
  — примитивы или вложенный dict, напр. `{"path": "source.pptx"}`,
  `{"command": "..."}`, `{"action": "poll", "sessionId": "..."}`).

Пример (строка #1, обрезано):

```json
[{"seq":1,"order":5,"outcome":"unknown",
  "event_id":"full_event_sha256:5c96…#call_01c9690b-…:0",
  "arguments":{"path":"source.xlsx"},"exit_code":null,"tool_name":"read",
  "error_type":null,"raw_status":null,"global_order":0,"result_state":"unknown",
  "tool_call_id":"call_01c9690b-504a-4c34-a385-138498761770",
  "action_source":"native_supplement","category_rule":null,"error_evidence":null,
  "inline_complete":null,"step_attempt_id":"a31f548f-a0d8-528e-9ce4-82383e9f91d4",
  "stream_sequence":5,"trace_stream_id":"7ae06a28-11d9-5836-8b4a-d97daec62a47",
  "result_event_ids":[],"result_text_wire":null,"result_truncated":null,
  "agent_session_key":null,"recovery_eligible":null,"result_pair_state":"missing_result",
  "action_block_index":0,"body_object_sha256":"5c96…","raw_arguments_wire":"{\"path\":\"source.xlsx\"}",
  "normalized_category":null,"result_object_sha256":null,"tool_execution_status":null,
  "result_inline_complete":null,"result_stream_complete":null,"arguments_object_sha256":null,
  "canonical_arguments_wire":"\"{\\\"path\\\":\\\"source.xlsx\\\"}\"",
  "argument_evidence_event_sha256":null}]
```

## 3. Полный набор ключей

### Уровень 1 (37 ключей, объединение по всем элементам 3 строк)

```
action_block_index, action_source, agent_session_key, argument_evidence_event_sha256,
arguments, arguments_object_sha256, body_object_sha256, canonical_arguments_wire,
category_rule, error_evidence, error_type, event_id, exit_code, global_order,
inline_complete, normalized_category, order, outcome, raw_arguments_wire, raw_status,
recovery_eligible, result_event_ids, result_inline_complete, result_object_sha256,
result_pair_state, result_state, result_stream_complete, result_text_wire,
result_truncated, seq, step_attempt_id, stream_sequence, tool_call_id,
tool_execution_status, tool_name, trace_stream_id
```

### Уровень 2 (ключи внутри `arguments`, объединение)

```
action, code, command, content, path, sessionId
```

## 4. Сопоставление с ожидаемыми полями (ТЗ Шага 1)

| ожидаемое поле | фактический ключ | примечание |
|---|---|---|
| `action` / `tool_name` | **`tool_name`** | на уровне 1 ключа `action` **нет**; вложенный `arguments.action` (напр. `"poll"`) — под-команда, не имя инструмента |
| `arguments` | **`arguments`** | dict (или str); сохраняется как есть, парсит `taxonomy`. Рядом: `raw_arguments_wire`, `canonical_arguments_wire` |
| `trace_stream_id` | **`trace_stream_id`** | UUID-строка (поток события) |
| `event_order` / `event_id` | `event_id` — **строка**, не `int` (`full_event_sha256:…#call:0`) → `event_order` = **позиционный индекс** (правило ТЗ). Рядом интовые: `order`, `seq`, `global_order`, `stream_sequence` | в recon `order == stream_sequence` (внутрипоточный порядок), `global_order` — глобальный по цепочке |
| `action_status` / `outcome` | **`outcome`** (`unknown`/`confirmed_success`/…); рядом `raw_status`, `result_state`, `tool_execution_status` | `parquet_source` берёт `action_status` если есть, иначе `outcome` |
| `result_text` / `result_text_wire` | **`result_text_wire`** | текст-ответ инструмента (JSON-строкой); ключа `result_text` нет |
| `step_attempt_id` | **`step_attempt_id`** | UUID-строка (шаг) |
| `tool_call_id` | **`tool_call_id`** | id вызова инструмента (связь действие↔результат) |

### Прочие значимые поля (попадают в проброс `parquet_source`)

| ключ | смысл |
|---|---|
| `seq` | порядковый номер действия в `actions` (1-based) |
| `order` / `stream_sequence` | внутрипоточный порядок события (совпадают в recon) |
| `global_order` | глобальный порядок действия в цепочке |
| `action_block_index` | индекс блока действия (используется графом для id узла) |
| `agent_session_key` | ключ сессии агента (может быть `null`) |
| `action_source` | `canonical` / `native_supplement` / … |
| `body_object_sha256`, `result_object_sha256` | хэши тел событий |

## 5. Следствия для pipeline

* `step_index` в `actions_json` **отсутствует** → `parquet_source.load_actions_df`
  кладёт `step_index = None` (граф это переносит: `_node_sort_key` → `-1`). Для
  `n_parallel_blocks`/`n_step_switches` (в БД считаются по `step_index`) значения
  могут отличаться от SQL-пути — см. `PARQUET_PIPELINE.md`.
* `event_order` = позиционный индекс (ТЗ). Если нужен внутрипоточный/глобальный
  порядок — доступны `order`/`stream_sequence`/`global_order` в самом элементе.
* `event_type`/`stream_kind`/`role` в действиях нет (это только действия) — мысли
  приходят отдельным parquet (см. `PARQUET_PIPELINE.md`).

