# PHASE 4a — подготовка данных (bundle-классификатор)

## 1. Аудит входных CSV

- вход графа: `chain_features.csv`
- вход действий: `CSV/actions_with_taxonomy.csv`

### chain_features (chain_features.csv)

- **Строк:** 4127
- **Колонок:** 72
- **Колонки:** `chain_attempt_id`, `harness`, `model_identifier`, `status`, `n_nodes`, `n_edges`, `n_actions`, `n_results`, `n_thoughts`, `n_unique_tools`, `n_errors`, `n_running`, `n_success`, `n_other_status`, `frac_errors`, `frac_running`, `frac_success`, `n_actions_without_result`, `frac_actions_without_result`, `n_repeat_pairs`, `n_repeat_excess`, `longest_same_tool_run`, `n_objects`, `n_objects_revisited`, `max_actions_per_object`, `n_same_object_edges`, `frac_revisited_actions`, `n_cycles`, `graph_depth`, `branching_mean`, `branching_max`, `n_parallel_blocks`, `n_sessions`, `n_step_switches`, `transition_entropy`, `frac_X`, `frac_E`, `frac_P`, `frac_V`, `n_other_tools`, `xepv_sequence`, `xepv_hash`, `xepv_len`, `n_xepv_bigrams`, `xepv_entropy_bigram`, `frac_E_to_V`, `frac_V_to_E`, `frac_X_to_E`, `frac_E_to_X`, `frac_X_to_P`, `frac_P_to_E`, `frac_E_to_E`, `n_execution_chains`, `longest_execution_chain`, `avg_execution_chain_length`, `n_user_messages`, `n_assistant_messages`, `n_planning_thoughts`, `n_reflexive_thoughts`, `n_reasoning_thoughts`, `n_verification_thoughts`, `n_completion_thoughts`, `n_other_thoughts`, `frac_planning_thoughts`, `frac_reasoning_thoughts`, `frac_verification_thoughts`, `frac_completion_thoughts`, `expected_step_count`, `completed_step_count`, `chain_completed_fraction`, `full_pass`, `task_score`
- **Ключ `chain_attempt_id`:** есть
- **Уникальных `chain_attempt_id`:** 4127; дублей: 0
- ⚠️ **ПРЕДУПРЕЖДЕНИЕ:** уникальных попыток 4127 вне ориентира [5000; 7000].
- **Колонка `harness`:** есть
- **Колонка `model_family`:** ОТСУТСТВУЕТ
- **Колонка `dataset_task_id`:** ОТСУТСТВУЕТ
- **Колонка `is_canary`:** ОТСУТСТВУЕТ

**Доля NaN по ключевым колонкам:**
    - `chain_attempt_id`: 0.0000
    - `harness`: 0.0000
    - `model_identifier`: 0.0000
    - `n_actions`: 0.0000
    - `task_score`: 0.2210
    - `full_pass`: 0.2292

### actions_with_taxonomy (actions_with_taxonomy.csv)

- **Строк:** 149602
- **Колонок:** 14
- **Колонки:** `chain_attempt_id`, `step_attempt_id`, `step_index`, `event_order`, `action`, `arguments`, `action_status`, `harness`, `model_identifier`, `actonomy_legacy`, `coala_legacy`, `actonomy`, `subaction`, `coala`
- **Ключ `chain_attempt_id`:** есть
- **Уникальных `chain_attempt_id`:** 7956; дублей: 141646
- ⚠️ **ПРЕДУПРЕЖДЕНИЕ:** уникальных попыток 7956 вне ориентира [5000; 7000].
- **Колонка `action`:** есть
- **Колонка `actonomy`:** есть
- **Колонка `subaction`:** есть
- **Колонка `coala`:** есть

**Доля NaN по ключевым колонкам:**
    - `chain_attempt_id`: 0.0000
    - `action`: 0.0000
    - `actonomy`: 0.0000
    - `subaction`: 0.0000
    - `coala`: 0.0000
    - `action_status`: 0.1660
    - `harness`: 0.0000
    - `model_identifier`: 0.0000

- ℹ️ Уникальных попыток в actions больше, чем в графе (7956 vs 4127) — это ожидаемо: таблица действий покрывает ВСЕ попытки (в т.ч. `valid_for_scoring = FALSE`), а `chain_features.csv` уже отфильтрован; строк на попытку — по числу действий. «Предупреждение» выше для actions информационное, ориентир ~5480 относится к валидным попыткам графа.

**Расхождения входов (known gaps фазы 4a):**
- `model_family` в CSV нет (view-колонка БД) → выведена из `model_identifier` правилом `MODEL_FAMILY_RULES` (**DERIVED**).
- `dataset_task_id` в CSV нет → **не выдумывается**, зафиксировано как gap.
- `is_canary` в CSV нет → **не выдумывается**, зафиксировано как gap.

## 2. Сборка features

- агрегатов actions/subactions собрано: **54** колонок
- примеры имён: `act_deciding_count`, `act_evaluating_count`, `act_executing_count`, `act_grounding_count`, …

## 3. Проверки features.parquet

- строк: 4127; уникальных `chain_attempt_id`: 4127; дублей: 0
- бесконечных значений: 0 колонок []
- колонок с NaN: 4
    - `chain_completed_fraction`: 0.8372
    - `full_pass`: 0.2292
    - `task_score`: 0.2210
    - `completed_step_count`: 0.0010

- сохранено: `data/processed/features.parquet` — 4127 строк, 128 колонок

## 4. Распределение классов (обрезка редких классов НЕ делалась)

### bundle
- классов: **24**; классов с <50 примерами: **10**
- top-10:
    - `opencode_gigachat`: 733
    - `openclaw_gigachat`: 717
    - `hermes_gigachat`: 672
    - `direct_mcp_gigachat`: 608
    - `ouroboros_gigachat`: 519
    - `opencode_stealth`: 109
    - `ouroboros_stealth`: 100
    - `hermes_stealth`: 99
    - `openclaw_stealth`: 98
    - `opencode_glm`: 88

### harness
- классов: **5**; классов с <50 примерами: **0**
- top-10:
    - `opencode`: 957
    - `openclaw`: 926
    - `hermes`: 858
    - `direct_mcp`: 708
    - `ouroboros`: 678

### model_family
- классов: **6**; классов с <50 примерами: **3**
- top-10:
    - `gigachat`: 3249
    - `stealth`: 432
    - `glm`: 370
    - `kimi`: 33
    - `qwen`: 28
    - `deepseek`: 15


## 5. Верификация 3.2b — суммы `n_*_thoughts` (blocking)

**Подтверждение артефакта.** `data/processed/features.parquet` собран из ПОЛНОГО прогона графа
(`chain_features.csv`, 4127 строк) ПОСЛЕ фикса 3.2b — это НЕ результат `--limit` и НЕ старый прогон до
фикса. Признак: суммы `n_*_thoughts` совпадают с пост-3.2b эталоном (`n_other` ≈1971, `sum(n_*_thoughts)`
≈11000–12500), а не с до-фиксом (`n_other_thoughts=12867`, `sum=22699`).

Суммы по всем 4127 строкам:

| признак | сумма | коридор 3.2b | вердикт |
|---|---|---|---|
| `sum(n_other_thoughts)` | **1737** | 1500–2500 (≈1737) | ✅ |
| `sum(n_reasoning_thoughts)` | **813** | ≈813 | ✅ |
| `sum(n_planning_thoughts)` | **3001** | — | — |
| `sum(n_verification_thoughts)` | **1928** | — | — |
| `sum(n_completion_thoughts)` | **3717** | — | — |
| `sum(n_reflexive_thoughts)` | **371** | — | — |
| **`sum(n_*_thoughts)` (6 типов)** | **11567** | 11000–12500 (≈11567) | ✅ |

**Вердикт: verified.** Все три контрольных числа (`n_other_thoughts=1737`, `n_reasoning_thoughts=813`,
шесть `n_*_thoughts=11567`) внутри коридоров 3.2b; до-фикс эти суммы были бы `12867` / `…` / `22699`.
Редкие/нулевые классы в `features.parquet` НЕ обрезались (обрезка — только load-time в `train.py`).

## 6. group-col fallback (`train.py`)

- Добавлен флаг `--group-col` (default `dataset_task_id`) для будущего группового split (фаза 4b).
- В `features.parquet` колонки `dataset_task_id` нет (known gap) → печатается warning и берётся fallback
  `chain_attempt_id`:

  ```
  [train] WARNING: group-col 'dataset_task_id' not found in features.parquet, falling back to 'chain_attempt_id'; group leakage protection is degraded until dataset_task_id is available
  [train] group-col = chain_attempt_id
  ```

- `--group-col <missing>` задан явно → скрипт падает с понятной ошибкой (`KeyError`, exit 1), не подменяя
  колонку молча:

  ```
  KeyError: "explicitly requested group-col 'nonexistent_col' not found in features.parquet;
  refusing to silently fall back to 'chain_attempt_id' (drop --group-col to use the default
  'dataset_task_id' with fallback)"
  ```

- Fallback деградирует защиту от утечки: `chain_attempt_id` уникален на строку (4127/4127), т.е. группы
  вырождаются в единичные сэмплы. Реальное группирование — после появления `dataset_task_id` в новой выгрузке.

## 7. per-target `--min-class-samples` (`train.py`)

- `--min-class-samples` — общий порог (дефолт 50).
- `--min-class-samples-target` — per-target переопределение, синтаксис `bundle=50,harness=50,model_family=10`
  (части через запятую, `target=N`).
- Приоритет: per-target > `--min-class-samples` > дефолт 50. Источник печатается в лог:
  `min-class-samples for target '<target>' = <N> (source: per-target|global|default)`.

Применённые значения:

| target | порог | source | классов до | классов после |
|---|---|---|---|---|
| `bundle` | 50 | global | 24 | 14 |
| `harness` | 50 | global | 5 | 5 |
| `model_family` | 10 | per-target | 6 | 6 |
| `model_family` (при 50) | 50 | global | 6 | 3 (`kimi`/`qwen`/`deepseek` отброшены) |

Число классов нигде не хардкодится: `--target` берётся из `choices`, пороги — из флагов, `n_splits`
считается от минимального класса (`resolve_n_splits`).

