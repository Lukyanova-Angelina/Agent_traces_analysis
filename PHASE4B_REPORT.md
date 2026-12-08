# PHASE 4b — обучение baseline-классификаторов (LR + LightGBM)

- вход: `data/processed/features.parquet` — 4127 строк
- group-col: `chain_attempt_id`
  - WARNING: group-col 'dataset_task_id' not found in features.parquet, falling back to 'chain_attempt_id'; group leakage protection is degraded until dataset_task_id is available
- модели: `lr`, `lgbm`; random_state = 42
- финальная модель на всех данных НЕ обучалась: 4b — только CV-оценка.

## 1. Спецификация X

Признаки X одинаковы для всех трёх target — всего **120** колонок (все числовые: int/float/bool).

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
act_learning_count  act_memory_count  act_planning_count  act_retrieval_count  act_deciding_frac
act_evaluating_frac  act_executing_frac  act_grounding_frac  act_learning_frac  act_memory_frac
act_planning_frac  act_retrieval_frac  subact_accepting_rejecting_count  subact_against_goals_count  subact_against_gold_references_count
subact_decomposing_tasks_count  subact_executing_debug_count  subact_executing_plan_count  subact_formulating_workflows_count  subact_from_local_corpus_count
subact_from_open_web_count  subact_from_relevant_context_count  subact_from_skill_library_count  subact_modifying_plans_count  subact_reading_memory_count
subact_storing_information_count  subact_terminating_count  subact_updating_reasoning_count  subact_with_digital_environments_count  subact_with_other_agents_count
subact_with_users_count  subact_accepting_rejecting_frac  subact_against_goals_frac  subact_against_gold_references_frac  subact_decomposing_tasks_frac
subact_executing_debug_frac  subact_executing_plan_frac  subact_formulating_workflows_frac  subact_from_local_corpus_frac  subact_from_open_web_frac
subact_from_relevant_context_frac  subact_from_skill_library_frac  subact_modifying_plans_frac  subact_reading_memory_frac  subact_storing_information_frac
subact_terminating_frac  subact_updating_reasoning_frac  subact_with_digital_environments_frac  subact_with_other_agents_frac  subact_with_users_frac
```

**Исключённые колонки и причины:**

- `bundle`
- `harness`
- `model_family`
- `model_identifier`
- `chain_attempt_id`
- `dataset_task_id` — в `features.parquet` отсутствует
- `xepv_hash`
- `xepv_sequence`
- `status`

- `bundle`/`harness`/`model_family` — целевые переменные.
- `model_identifier` — прямой источник `model_family`/`bundle` (утечка).
- `chain_attempt_id` — идентификатор строки; `dataset_task_id` — групповой ключ.
- `xepv_hash`/`xepv_sequence` — строковые производные XEPV.
- `status` — служебный статус попытки.

## 2. Загрузка и load-time фильтрация

| target | min_class_samples | строк до | классов до | строк после | классов после | отброшено |
|---|---|---|---|---|---|---|
| `bundle` | 50 | 4127 | 24 | 4025 | 14 | 10 |
| `harness` | 50 | 4127 | 5 | 4127 | 5 | 0 |
| `model_family` | 10 | 4127 | 6 | 4127 | 6 | 0 |

- `bundle`, отброшены классы с count < 50: `hermes_deepseek` (1), `ouroboros_qwen` (1), `opencode_deepseek` (1), `openclaw_qwen` (6), `hermes_qwen` (10), `opencode_qwen` (11), `openclaw_deepseek` (13), `opencode_kimi` (15), `openclaw_kimi` (18), `direct_mcp_stealth` (26).

## 3. Split (StratifiedGroupKFold, shuffle=True, random_state=42)

| target | n_splits запрошено | применено | размеры test-фолдов | минимальный класс | count по фолдам |
|---|---|---|---|---|---|
| `bundle` | 5 | 5 | [805, 805, 805, 805, 805] | `ouroboros_glm` | [12, 12, 11, 12, 11] |
| `harness` | 5 | 5 | [826, 825, 826, 825, 825] | `ouroboros` | [135, 135, 136, 136, 136] |
| `model_family` | 5 | 5 | [826, 826, 825, 825, 825] | `deepseek` | [3, 3, 3, 3, 3] |

Fallback `n_splits` не потребовался ни для одного target (применено 5).

Индексы фолдов (train/test) сохранены в `reports/4b/<target>_folds.json`.

## 4. Результаты (CV, mean ± std по фолдам)

| target | model | macro-F1 | weighted-F1 | top-2 accuracy | macro-F1 (pooled OOF) |
|---|---|---|---|---|---|
| `bundle` | `lr` | 0.9028 ± 0.0109 | 0.9459 ± 0.0052 | 0.9893 | 0.9031 |
| `bundle` | `lgbm` | 0.9315 ± 0.0090 | 0.9706 ± 0.0036 | 0.9933 | 0.9311 |
| `harness` | `lr` | 0.9775 ± 0.0048 | 0.9758 ± 0.0050 | 0.9959 | 0.9775 |
| `harness` | `lgbm` | 0.9892 ± 0.0033 | 0.9884 ± 0.0035 | 0.9985 | 0.9892 |
| `model_family` | `lr` | 0.7036 ± 0.0247 | 0.9232 ± 0.0094 | 0.9826 | 0.6976 |
| `model_family` | `lgbm` | 0.7478 ± 0.0488 | 0.9617 ± 0.0044 | 0.9896 | 0.7487 |

### Per-class recall (mean по фолдам)

**`bundle`** (14 классов):

| класс | LR | LGBM |
|---|---|---|
| `direct_mcp_gigachat` | 0.9474 | 0.9951 |
| `direct_mcp_glm` | 0.8648 | 0.8105 |
| `hermes_gigachat` | 0.9286 | 0.9866 |
| `hermes_glm` | 0.9467 | 0.9067 |
| `hermes_stealth` | 0.9800 | 0.9595 |
| `openclaw_gigachat` | 0.9610 | 0.9861 |
| `openclaw_glm` | 0.9067 | 0.8790 |
| `openclaw_stealth` | 0.9184 | 0.9489 |
| `opencode_gigachat` | 0.9754 | 0.9891 |
| `opencode_glm` | 0.7752 | 0.7967 |
| `opencode_stealth` | 0.9087 | 0.8905 |
| `ouroboros_gigachat` | 0.9711 | 0.9884 |
| `ouroboros_glm` | 0.7773 | 0.8636 |
| `ouroboros_stealth` | 0.9500 | 0.9500 |

**`harness`** (5 классов):

| класс | LR | LGBM |
|---|---|---|
| `direct_mcp` | 1.0000 | 0.9986 |
| `hermes` | 0.9510 | 0.9895 |
| `openclaw` | 0.9730 | 0.9827 |
| `opencode` | 0.9739 | 0.9801 |
| `ouroboros` | 0.9882 | 0.9956 |

**`model_family`** (6 классов):

| класс | LR | LGBM |
|---|---|---|
| `deepseek` | 0.8667 | 0.6667 |
| `gigachat` | 0.9418 | 0.9883 |
| `glm` | 0.7946 | 0.8595 |
| `kimi` | 0.7667 | 0.6429 |
| `qwen` | 0.6800 | 0.4733 |
| `stealth` | 0.8657 | 0.9190 |

## 5. Главный вывод: bundle vs harness vs model_family

- Лучший macro-F1: **bundle = 0.9315** (`lgbm`), harness = 0.9892 (`lgbm`), model_family = 0.7478 (`lgbm`).

**Вердикт:** bundle занимает промежуточное положение — между harness (выше) и model_family (ниже). Похоже, основной разделяющий сигнал признаков — это harness (он отделим почти идеально), а добавление model_family ВНУТРИ каждого harness снижает качество, особенно на малых комбинациях (glm/stealth). То есть «выигрыш» bundle в значительной степени наследуется от лёгкой отделимости harness.

Диагностические target (`harness`, `model_family`) — контроль: признаки предсказывают harness почти идеально (macro-F1 ≈ 0.98–0.99), что может указывать на harness-специфичные артефакты признаков, а не на «семантику» агента. `model_family` предсказывается заметно хуже — это более сложный (и потенциально более содержательный) сигнал.

## 6. Где путается bundle: top-5 пар классов по числу ошибок

Confusion matrix (pooled OOF), модель `lgbm`:

| true → pred | ошибок |
|---|---|
| `direct_mcp_glm` → `direct_mcp_gigachat` | 14 |
| `opencode_glm` → `opencode_stealth` | 14 |
| `opencode_stealth` → `opencode_glm` | 10 |
| `hermes_gigachat` → `openclaw_gigachat` | 7 |
| `openclaw_gigachat` → `hermes_gigachat` | 7 |

## 7. Ошибки внутри одного harness vs внутри одной model (bundle)

- всего ошибок (вне диагонали): **118**
- внутри одного harness (разные model_family): **73** (61.9%)
- внутри одной model_family (разные harness): **38** (32.2%)
- прочие (и среда, и модель разные): **7** (5.9%)

## 8. Ограничения

- **4127 строк**, **14 bundle-классов**, минимальный класс — 58 (`ouroboros_glm`); на малых классах метрики шумные (recall заметно гуляет от фолда к фолду).
- **`dataset_task_id` отсутствует** в выгрузке → split идёт по fallback `chain_attempt_id` (уникален на строку): групповая защита от утечки вырождается, честный group leakage protection не обеспечен.
- `model_family` — DERIVED из `model_identifier` (в CSV колонки нет).
- Ранняя остановка LGBM — на внутреннем validation-фолде внутри train; test-фолд для неё НЕ используется.
- Гиперпараметры НЕ тюнились (baseline); `is_canary` как ковариата не учтён.
- sklearn >= 1.7: параметр `multi_class` у `LogisticRegression` удалён — используется мультиномиальный режим по умолчанию для `lbfgs` (поведение эквивалентно).

## 9. Что дальше — фаза 4c (в этом прогоне НЕ начата)

- Интерпретация: разбор `reports/4b/<target>_<model>_feature_importance.csv` (top-30).
- Анализ confusion matrix (разделы 6–7) и harness-специфичных артефактов признаков.
- После появления `dataset_task_id` — честный групповой split и переоценка.

