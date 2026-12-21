# PHASE 4c — обучение baseline-классификаторов (LR + LightGBM)

- вход: `data/processed/features_v2.parquet` — 7542 строки
- group-col: `dataset_task_id` (non-null 7542, uniq 556) — fallback на `chain_attempt_id` **не использовался**
- модели: `lr`, `lgbm`; random_state = 42
- финальная модель на всех данных НЕ обучалась: 4c — только CV-оценка.

> Сводка (по кросс-валидации на выгрузке из ≈7,5 тыс. попыток): bundle ≈0,92,
> harness ≈0,97, model_family ≈0,73. Это прогон **4c** (`features_v2`); финальный
> канон — прогон **4d** (`features_v3`): 0.9176 / 0.9754 / 0.7343 (`PHASE4D_REPORT.md`).

## 1. Спецификация X

Признаки X одинаковы для всех трёх target — всего **124** колонок (все числовые: int/float/bool).

```
n_nodes  n_edges  n_actions  n_results  n_thoughts
n_unique_tools  n_errors  n_running  n_success  n_other_status
frac_errors  frac_running  frac_success  n_actions_without_result  frac_actions_without_result
n_repeat_pairs  n_repeat_excess  longest_same_tool_run  n_objects  n_objects_revisited
max_actions_per_object  n_same_object_edges  frac_revisited_actions  n_cycles  graph_depth
branching_mean  branching_max  n_parallel_blocks  n_sessions  n_step_switches
transition_entropy  frac_X  frac_E  frac_P  frac_V
n_other_tools  xepv_len  n_xepv_bigrams  xepv_entropy_bigram  frac_E_to_V
frac_V_to_E  frac_X_to_E  frac_E_to_X  frac_X_to_P  frac_P_to_E
frac_E_to_E  n_execution_chains  longest_execution_chain  avg_execution_chain_length  n_user_messages
n_assistant_messages  n_planning_thoughts  n_reflexive_thoughts  n_reasoning_thoughts  n_verification_thoughts
n_completion_thoughts  n_other_thoughts  frac_planning_thoughts  frac_reasoning_thoughts  frac_verification_thoughts
frac_completion_thoughts  expected_step_count  completed_step_count  chain_completed_fraction  full_pass
task_score  act_deciding_count  act_evaluating_count  act_executing_count  act_grounding_count
act_learning_count  act_memory_count  act_other_count  act_planning_count  act_retrieval_count
act_deciding_frac  act_evaluating_frac  act_executing_frac  act_grounding_frac  act_learning_frac
act_memory_frac  act_other_frac  act_planning_frac  act_retrieval_frac  subact_accepting_rejecting_count
subact_against_goals_count  subact_against_gold_references_count  subact_decomposing_tasks_count  subact_executing_debug_count  subact_executing_plan_count
subact_formulating_workflows_count  subact_from_local_corpus_count  subact_from_open_web_count  subact_from_relevant_context_count  subact_from_skill_library_count
subact_modifying_plans_count  subact_reading_memory_count  subact_storing_information_count  subact_terminating_count  subact_unknown_count
subact_updating_reasoning_count  subact_with_digital_environments_count  subact_with_other_agents_count  subact_with_users_count  subact_accepting_rejecting_frac
subact_against_goals_frac  subact_against_gold_references_frac  subact_decomposing_tasks_frac  subact_executing_debug_frac  subact_executing_plan_frac
subact_formulating_workflows_frac  subact_from_local_corpus_frac  subact_from_open_web_frac  subact_from_relevant_context_frac  subact_from_skill_library_frac
subact_modifying_plans_frac  subact_reading_memory_frac  subact_storing_information_frac  subact_terminating_frac  subact_unknown_frac
subact_updating_reasoning_frac  subact_with_digital_environments_frac  subact_with_other_agents_frac  subact_with_users_frac
```

**Исключённые колонки и причины:**

- `bundle`
- `harness`
- `model_family`
- `model_identifier`
- `chain_attempt_id`
- `dataset_task_id`
- `xepv_hash`
- `xepv_sequence`
- `status`
- `is_canary`

- `bundle`/`harness`/`model_family` — целевые переменные.
- `model_identifier` — прямой источник `model_family`/`bundle` (утечка).
- `chain_attempt_id` — идентификатор строки; `dataset_task_id` — групповой ключ.
- `xepv_hash`/`xepv_sequence` — строковые производные XEPV.
- `status` — служебный статус попытки.

## 2. Загрузка и load-time фильтрация

| target | min_class_samples | строк до | классов до | строк после | классов после | отброшено |
|---|---|---|---|---|---|---|
| `bundle` | 50 | 7542 | 26 | 7371 | 17 | 9 |
| `harness` | 50 | 7542 | 5 | 7542 | 5 | 0 |
| `model_family` | 10 | 7542 | 6 | 7542 | 6 | 0 |

- `bundle`, отброшены классы с count < 50: `ouroboros_qwen` (1), `openclaw_qwen` (6), `hermes_qwen` (10), `opencode_qwen` (11), `opencode_kimi` (15), `openclaw_kimi` (18), `direct_mcp_stealth` (26), `ouroboros_deepseek` (40), `opencode_deepseek` (44).

## 3. Split (StratifiedGroupKFold, shuffle=True, random_state=42)

| target | n_splits запрошено | применено | размеры test-фолдов | минимальный класс | count по фолдам |
|---|---|---|---|---|---|
| `bundle` | 5 | 5 | [1463, 1476, 1476, 1478, 1478] | `hermes_deepseek` | [10, 10, 10, 10, 10] |
| `harness` | 5 | 5 | [1510, 1503, 1507, 1508, 1514] | `opencode` | [263, 262, 261, 263, 263] |
| `model_family` | 5 | 5 | [1509, 1504, 1508, 1511, 1510] | `qwen` | [7, 0, 6, 6, 9] |

Заметки split:
- `model_family`: WARNING: stratification incomplete at n_splits=5: fold 1: классы отсутствуют в test: ['qwen']

Индексы фолдов (train/test) сохранены в `reports/4c/<target>_folds.json`.

## 4. Результаты (CV, mean ± std по фолдам)

| target | model | macro-F1 | weighted-F1 | top-2 accuracy | macro-F1 (pooled OOF) |
|---|---|---|---|---|---|
| `bundle` | `lr` | 0.8510 ± 0.0183 | 0.8925 ± 0.0158 | 0.9715 | 0.8476 |
| `bundle` | `lgbm` | 0.9180 ± 0.0089 | 0.9565 ± 0.0063 | 0.9883 | 0.9186 |
| `harness` | `lr` | 0.9396 ± 0.0158 | 0.9395 ± 0.0161 | 0.9822 | 0.9396 |
| `harness` | `lgbm` | 0.9717 ± 0.0065 | 0.9720 ± 0.0063 | 0.9944 | 0.9717 |
| `model_family` | `lr` | 0.5969 ± 0.0252 | 0.8714 ± 0.0038 | 0.9625 | 0.5985 |
| `model_family` | `lgbm` | 0.7352 ± 0.0247 | 0.9669 ± 0.0028 | 0.9928 | 0.7339 |

### Per-class recall (mean по фолдам)

**`bundle`** (17 классов):

| класс | LR | LGBM |
|---|---|---|
| `direct_mcp_deepseek` | 0.9833 | 0.9833 |
| `direct_mcp_gigachat` | 0.9613 | 0.9913 |
| `direct_mcp_glm` | 0.9139 | 0.9220 |
| `hermes_deepseek` | 0.9400 | 0.7600 |
| `hermes_gigachat` | 0.8533 | 0.9671 |
| `hermes_glm` | 0.8652 | 0.8107 |
| `hermes_stealth` | 0.9800 | 0.9489 |
| `openclaw_deepseek` | 0.9513 | 0.8885 |
| `openclaw_gigachat` | 0.8725 | 0.9731 |
| `openclaw_glm` | 0.9199 | 0.9199 |
| `openclaw_stealth` | 0.9395 | 0.9079 |
| `opencode_gigachat` | 0.9357 | 0.9548 |
| `opencode_glm` | 0.8265 | 0.8697 |
| `opencode_stealth` | 0.9373 | 0.9092 |
| `ouroboros_gigachat` | 0.8328 | 0.9629 |
| `ouroboros_glm` | 0.7400 | 0.7600 |
| `ouroboros_stealth` | 0.8600 | 0.9400 |

**`harness`** (5 классов):

| класс | LR | LGBM |
|---|---|---|
| `direct_mcp` | 0.9864 | 0.9959 |
| `hermes` | 0.9253 | 0.9617 |
| `openclaw` | 0.9400 | 0.9787 |
| `opencode` | 0.9398 | 0.9535 |
| `ouroboros` | 0.9067 | 0.9682 |

**`model_family`** (6 классов):

| класс | LR | LGBM |
|---|---|---|
| `deepseek` | 0.8908 | 0.9143 |
| `gigachat` | 0.8630 | 0.9924 |
| `glm` | 0.7232 | 0.8454 |
| `kimi` | 0.8762 | 0.7286 |
| `qwen` | 0.2556 | 0.0000 |
| `stealth` | 0.8958 | 0.9168 |

## 5. Главный вывод: bundle vs harness vs model_family

- Лучший macro-F1: **bundle = 0.9180** (`lgbm`), harness = 0.9717 (`lgbm`), model_family = 0.7352 (`lgbm`).

**Вердикт:** bundle занимает промежуточное положение — между harness (выше) и model_family (ниже). Похоже, основной разделяющий сигнал признаков — это harness (он отделим почти идеально), а добавление model_family ВНУТРИ каждого harness снижает качество, особенно на малых комбинациях (glm/stealth). То есть «выигрыш» bundle в значительной степени наследуется от лёгкой отделимости harness.

Диагностические target (`harness`, `model_family`) — контроль: признаки предсказывают harness почти идеально (macro-F1 ≈ 0.98–0.99), что может указывать на harness-специфичные артефакты признаков, а не на «семантику» агента. `model_family` предсказывается заметно хуже — это более сложный (и потенциально более содержательный) сигнал.

## 6. Где путается bundle: top-5 пар классов по числу ошибок

Confusion matrix (pooled OOF), модель `lgbm`:

| true → pred | ошибок |
|---|---|
| `opencode_gigachat` → `hermes_gigachat` | 26 |
| `ouroboros_gigachat` → `hermes_gigachat` | 26 |
| `hermes_gigachat` → `ouroboros_gigachat` | 20 |
| `hermes_gigachat` → `opencode_gigachat` | 18 |
| `ouroboros_glm` → `ouroboros_stealth` | 15 |

## 7. Ошибки внутри одного harness vs внутри одной model (bundle)

- всего ошибок (вне диагонали): **318**
- внутри одного harness (разные model_family): **131** (41.2%)
- внутри одной model_family (разные harness): **157** (49.4%)
- прочие (и среда, и модель разные): **30** (9.4%)

## 8. Ограничения

- **7542 строки** (7371 после отбора классов), **17 bundle-классов**, минимальный класс — 50 (`hermes_deepseek`); на малых классах метрики шумные (recall заметно гуляет от фолда к фолду).
- `group_col = dataset_task_id` (non-null 7542, uniq 556) — **fallback на `chain_attempt_id` не использовался**; честная групповая защита от утечки обеспечена.
- `is_canary` — **86 / 7456** (`t`/`f`), включён в `EXCLUDE_COLS` (в X не входит).
- `model_family` — DERIVED из `model_identifier` (в CSV колонки нет).
- Ранняя остановка LGBM — на внутреннем group-aware validation-фолде внутри train; test-фолд для неё НЕ используется.
- Гиперпараметры НЕ тюнились (baseline).
- sklearn >= 1.7: параметр `multi_class` у `LogisticRegression` удалён — используется мультиномиальный режим по умолчанию для `lbfgs` (поведение эквивалентно).

## 9. Что дальше — фаза 4d (выполнена)

- Интерпретация: разбор `reports/4d/<target>_<model>_feature_importance.csv` (top-30).
- Анализ confusion matrix (разделы 6–7) и harness-специфичных артефактов признаков.
- Фикс 9 «мёртвых» статусных колонок графа (`features_v3`) и переоценка — прогон **4d** (`PHASE4D_REPORT.md`).

