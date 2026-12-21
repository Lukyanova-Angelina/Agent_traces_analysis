# PHASE 5a — чистка коллинеарных пар X для LogisticRegression (варианты A/B)

- вход: `data/processed/features_v3.parquet` — 7542 строк, 134 колонки (**X = 124**), тот же файл, что в 4d
- модели: **только `lr`** (LightGBM **не обучался** — коллинеарность для него не критична)
- preprocessing / CV — 1:1 с 4d: `SimpleImputer(median)` → `StandardScaler` →
  `LogisticRegression(max_iter=5000, class_weight='balanced', solver='lbfgs', random_state=42)`;
  `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)`, group-col `dataset_task_id`
  (**fallback на `chain_attempt_id` не использовался** — в скрипте это СТОП-условие)
- load-time фильтр классов как в 4d: `bundle=50, harness=50, model_family=10`
- «Отзыв» (≈0,92 / 0,97 / 0,73) соответствует **LGBM**-числам 4d (0.9176 / 0.9754 / 0.7343) —
  LR-числа отчёта не меняются, 4d остаётся каноном
- реализации 4b/4c/4d **не менялись**: `train.py` не правился (в нём нет флага выбора модели —
  он всегда обучает LR+LGBM), вместо этого добавлен отдельный скрипт, который **импортирует**
  `train.py` и вызывает только LR-ветку

> Запуск (окружение 4c/4d: Python 3.13.14, numpy 2.2.6, pandas 2.3.3, sklearn 1.9.1,
> duckdb 2.0.1, joblib 1.6.0; pyarrow нет → чтение parquet через duckdb-фолбэк `train.load_features`):
> ```
> PYTHONPATH=$PWD/src:<uv-cache>/... /usr/bin/python3.13 -u -m agent_traces.lr_collinearity_5a --variant all
> ```
> Скрипт: `src/agent_traces/lr_collinearity_5a.py` (новый файл).

**Защищённые артефакты не изменялись**: md5 168 файлов (`features*.parquet`, `chain_features*.csv`,
`actions_with_taxonomy_v2.csv`, `roles_v2.parquet`, `features_compact_*`, `reports/4b|4b_baseline|4c|4d`,
`models/4b|4b_baseline|4c|4d`, `PHASE4C_REPORT.md`, `PHASE4D_REPORT.md`, `DOCS_Project/report.tex`,
`DOCS_Project/metrics.tex`, `pravki/otzyv*`) совпали до/после (0 расхождений, `md5sum -c` — 0 FAILED;
см. `reports/5a/protected_md5_check.txt`). git: ветка `final-solution`, HEAD `a88468be`,
изменённых tracked-файлов 0, коммитов нет.


## 1. Префлайт: что фактически в X = 124

| факт | значение |
|---|---|
| X | 124 колонки (все колонки `features_v3.parquet` кроме 10 `EXCLUDE_COLS`) |
| NaN в X | **15 колонок** (thoughts-производные 1041, `chain_completed_fraction` 6870, `task_score` 912, `full_pass` 946, `completed_step_count` 4) — паттерн как в 4d |
| inf в X | **0** |
| константные (nunique = 1) | `n_running`, `frac_running`, `n_cycles`, `n_parallel_blocks` — corr не определён (NaN), в пары не входят; в 5a **не трогали** (не коллинеарность) |
| пары \|corr\| > 0.95 | **47** → связных кластеров **25**, колонок в кластерах **59** |
| пары 0.90 < \|corr\| ≤ 0.95 | 6 (`frac_P~act_planning_frac` 0.9385, `frac_P~subact_decomposing_tasks_frac` 0.9371, `n_edges~n_same_object_edges` 0.9311, `n_edges~n_repeat_excess` 0.9245, `frac_E~frac_E_to_E` 0.9172, `subact_from_open_web_count~…_frac` 0.9032) — не трогали |
| `act_*_frac` | **9 колонок, сумма = 1.0000000000 во всех 7542 строках** (закрытая композиция) |
| `subact_*_frac` | **20 колонок, сумма = 1.0000000000 во всех 7542 строках** |

Артефакты префлайта: `reports/5a/feature_corr_v3_124.csv` (corr-матрица X=124),
`reports/5a/collinear_pairs_gt095.csv` (47 пар), `reports/5a/collinear_clusters.json`.

**Проверка ранее известных «идентичных/связанных» пар — по факту (не по памяти):**

| пара из памяти | факт |
|---|---|
| `n_actions == n_other_status == xepv_len` | `n_actions == xepv_len` — **побитово** (corr 1.000000, max\|diff\| 0); `n_other_status ≠ n_actions` — **corr 0.595259** (max\|diff\| 493, равно 4442/7542). Утверждение о тройке **неверно** |
| `n_objects_revisited == n_execution_chains` | corr **0.992081** (не идентичны: max\|diff\| 6, равно 7038/7542) |
| `frac_V == act_evaluating_frac` | **побитово** (corr 1.000000) |
| `act_learning_* == subact_updating_reasoning_*` | **побитово** (count и frac, corr 1.000000) |
| `act_other_* == subact_unknown_*` | **побитово** (count и frac, corr 1.000000) |
| `n_thoughts ↔ n_assistant_messages` | corr **0.997223** (max\|diff\| 17, равно 5993/7542) |
| дополнительно найдено | `graph_depth ~ n_actions` **0.999955**; `act_deciding_* ≡ subact_accepting_rejecting_*` (1.000000 / 0.999944); `subact_formulating_workflows_count ≡ …_frac` побитово |

## 2. Правило совместимости и два варианта X_lr

**Правила «1 колонка из каждой пары > 0.95», «act_*_frac 8/9» и «subact_*_frac 19/20» несовместимы.**
7 кластеров имеют вид ровно `{act_X_frac, subact_Y_frac}` (deciding/executing/grounding/learning/
other/planning/retrieval/evaluating): строгий отбор обязан снять по одной колонке из каждого, т.е.
потерять ≥7 колонок **либо из act-блока, либо из subact-блока**. Поэтому прогнаны оба варианта:

| | Вариант **A** (строгий) | Вариант **B** (блоки по правилам) |
|---|---|---|
| \|X_lr\| | **90** | **97** |
| dropped | **34** | **27** |
| остаточных пар \|corr\|>0.95 | **0** | **7** |
| `act_*_frac` | 8 / 9 | 8 / 9 |
| `subact_*_frac` | 9 / 20 | 19 / 20 |
| идея | 1 колонка на кластер | act- и subact-уровни коллинеарных frac-пар сохранены оба; при этом оба блока разорваны (count вместо frac там, где это совместимо) |

Выбор «кого оставить» в кластере: важности 4d-LR (max/mean по трём target) → 4d-LGBM → смысл
(act-уровень — родительский в таксономии отчёта; raw count вместо frac).
Все решения и причины — `reports/5a/collinear_clusters.json`, `reports/5a/variant_*/kept_cols.txt`,
`reports/5a/variant_*/dropped_cols.txt`.

### Вариант A — dropped_cols (34)

```
n_nodes, n_actions, n_thoughts, n_repeat_excess, n_objects_revisited, graph_depth, frac_V, xepv_len,
n_execution_chains, longest_execution_chain, completed_step_count, chain_completed_fraction,
act_other_count, act_deciding_frac, subact_accepting_rejecting_count, subact_against_goals_count,
subact_decomposing_tasks_count, subact_executing_plan_count, subact_from_local_corpus_count,
subact_storing_information_count, subact_unknown_count, subact_updating_reasoning_count,
subact_with_digital_environments_count, subact_accepting_rejecting_frac, subact_against_goals_frac,
subact_decomposing_tasks_frac, subact_executing_plan_frac, subact_formulating_workflows_frac,
subact_from_local_corpus_frac, subact_modifying_plans_frac, subact_unknown_frac,
subact_updating_reasoning_frac, subact_with_digital_environments_frac, subact_with_users_frac
```

### Вариант B — dropped_cols (27)

Как A, но:
* **не** выбывают `subact_against_goals_frac`, `subact_decomposing_tasks_frac`,
  `subact_executing_plan_frac`, `subact_from_local_corpus_frac`, `subact_unknown_frac`,
  `subact_updating_reasoning_frac`, `subact_with_digital_environments_frac` (это и есть 7 остаточных пар);
* дополнительно выбывают `subact_formulating_workflows_count`, `subact_modifying_plans_count`,
  `subact_with_users_count` (в этих трёх внутрисубакт-парах оставлен frac → блок subact 19/20).

Остаточные пары B: `act_learning_frac~subact_updating_reasoning_frac` 1.000000,
`act_other_frac~subact_unknown_frac` 1.000000, `act_planning_frac~subact_decomposing_tasks_frac`
0.998683, `act_retrieval_frac~subact_from_local_corpus_frac` 0.996897,
`act_grounding_frac~subact_with_digital_environments_frac` 0.996114,
`act_executing_frac~subact_executing_plan_frac` 0.994453,
`act_evaluating_frac~subact_against_goals_frac` 0.994412.

## 3. Прогон: контроль, что сравнение честное

| контроль | A | B |
|---|---|---|
| X_lr ⊆ X = 124 | ✅ (90 / 97) | ✅ |
| NaN-паттерн не хуже 4d (13 NaN-колонок из 15) | ✅ | ✅ |
| inf в X_lr | 0 | 0 |
| `group_col` | `dataset_task_id` (fallback не использовался) | то же |
| `n_splits` применено / запрошено | 5/5, редукции не было (все три target) | 5/5 |
| фолды идентичны 4d покомпонентно (`test_idx` каждого фолда) | ✅ bundle/harness/model_family | ✅ |
| размеры фолдов | bundle [1463, 1476, 1476, 1478, 1478]; harness [1510, 1503, 1507, 1508, 1514]; model_family [1509, 1504, 1508, 1511, 1510] | те же |
| n_samples / n_classes | bundle 7371/17; harness 7542/5; model_family 7542/6 | те же |
| LGBM | **не обучался** | **не обучался** |

## 4. СВЕРКА (СТОП-ГЕЙТ): macro-F1, LR

| target | 4d LR | **5a-A** (X_lr = 90) | **5a-B** (X_lr = 97) | Δ(4d−A) | Δ(4d−B) | σ (4d/A/B) |
|---|---|---|---|---|---|---|
| bundle | 0.865396 | 0.861142 | 0.864030 | **−0.004254** | **−0.001366** | 0.008569 / 0.008521 / 0.007993 |
| harness | 0.945680 | 0.944098 | 0.944456 | **−0.001582** | **−0.001225** | 0.015234 / 0.014244 / 0.014428 |
| model_family | 0.602947 | 0.599954 | 0.599612 | **−0.002993** | **−0.003335** | 0.034107 / 0.030124 / 0.031109 |

Все \|Δ\| < 0.005 (максимум 0.004254 — bundle/A), по модулю это **меньше одного σ** в каждом target.

Дополнительно:

| target | weighted-F1 4d / A / B | top-2 4d / A / B | macro-F1 по фолдам A | macro-F1 по фолдам B |
|---|---|---|---|---|
| bundle | 0.902749 / 0.899292 / 0.901180 | 0.976504 / 0.975014 / 0.974737 | 0.8494, 0.8522, 0.8693, 0.8671, 0.8677 | 0.8553, 0.8540, 0.8667, 0.8699, 0.8742 |
| harness | 0.945271 / 0.943572 / 0.943965 | 0.983544 / 0.983409 / 0.983808 | 0.9574, 0.9175, 0.9418, 0.9502, 0.9536 | 0.9580, 0.9175, 0.9431, 0.9489, 0.9549 |
| model_family | 0.877448 / 0.875530 / 0.875952 | 0.967515 / 0.964864 / 0.966323 | 0.6102, 0.5584, 0.5817, 0.6008, 0.6486 | 0.6097, 0.5610, 0.5747, 0.6019, 0.6508 |

## 5. Сходимость LR и warning'и

| вариант | target | `n_iter_` по фолдам | `max_iter` | фолдов с `n_iter_ >= max_iter` |
|---|---|---|---|---|
| A | bundle | [226, 253, 212, 278, 219] | 5000 | **0** |
| A | harness | [106, 124, 109, 114, 108] | 5000 | **0** |
| A | model_family | [205, 209, 199, 211, 235] | 5000 | **0** |
| B | bundle | [237, 254, 254, 259, 292] | 5000 | **0** |
| B | harness | [132, 117, 114, 116, 115] | 5000 | **0** |
| B | model_family | [212, 235, 228, 206, 261] | 5000 | **0** |

Warning'и (полный текст — в `reports/5a/variant_*/summary.json`):

* ровно **один** уникальный на каждый прогон — `FutureWarning: 'n_jobs' has no effect since 1.8 and will be
  removed in 1.10. You provided 'n_jobs=-1'` (sklearn 1.9.1; генерируется внутри `train.fit_fold`, т.е.
  присутствует и в 4d-коде — не новое поведение, на метрики не влияет);
* `model_family`: `WARNING: stratification incomplete at n_splits=5: fold 1: классы отсутствуют в test:
  ['qwen']` — то же, что в 4d (малый класс `qwen`, 28 строк / 4 задачи); не СТОП.



## 6. Per-class Precision / Recall / F1 (pooled out-of-fold), §6.2-стиль

### 6.1 `bundle` (17 классов, n = 7371)

| класс | n | P 4d | R 4d | F1 4d | P A | R A | F1 A | P B | R B | F1 B |
|---|---|---|---|---|---|---|---|---|---|---|
| direct_mcp_deepseek | 62 | 0.9531 | 0.9839 | 0.9683 | 0.9683 | 0.9839 | 0.9760 | 0.9531 | 0.9839 | 0.9683 |
| direct_mcp_gigachat | 1262 | 0.9879 | 0.9675 | 0.9776 | 0.9862 | 0.9659 | 0.9760 | 0.9862 | 0.9643 | 0.9752 |
| direct_mcp_glm | 126 | 0.8219 | 0.9524 | 0.8824 | 0.8079 | 0.9683 | 0.8809 | 0.8013 | 0.9603 | 0.8736 |
| hermes_deepseek | 50 | 0.6438 | 0.9400 | 0.7642 | 0.6438 | 0.9400 | 0.7642 | 0.6620 | 0.9400 | 0.7769 |
| hermes_gigachat | 1308 | 0.8805 | 0.8563 | 0.8682 | 0.8743 | 0.8509 | 0.8625 | 0.8787 | 0.8586 | 0.8685 |
| hermes_glm | 126 | 0.5806 | 0.8571 | 0.6923 | 0.5722 | 0.8492 | 0.6837 | 0.5922 | 0.8413 | 0.6951 |
| hermes_stealth | 99 | 0.8739 | 0.9798 | 0.9238 | 0.8829 | 0.9899 | 0.9333 | 0.8649 | 0.9697 | 0.9143 |
| openclaw_deepseek | 62 | 0.7250 | 0.9355 | 0.8169 | 0.7342 | 0.9355 | 0.8227 | 0.7375 | 0.9516 | 0.8310 |
| openclaw_gigachat | 1374 | 0.9398 | 0.8865 | 0.9124 | 0.9415 | 0.8792 | 0.9093 | 0.9425 | 0.8821 | 0.9113 |
| openclaw_glm | 124 | 0.8947 | 0.9597 | 0.9261 | 0.9084 | 0.9597 | 0.9333 | 0.9154 | 0.9597 | 0.9370 |
| openclaw_stealth | 98 | 0.9588 | 0.9490 | 0.9538 | 0.9684 | 0.9388 | 0.9534 | 0.9688 | 0.9490 | 0.9588 |
| opencode_gigachat | 995 | 0.9384 | 0.9497 | 0.9441 | 0.9401 | 0.9457 | 0.9429 | 0.9399 | 0.9437 | 0.9418 |
| opencode_glm | 138 | 0.7550 | 0.8261 | 0.7889 | 0.7290 | 0.8188 | 0.7713 | 0.7451 | 0.8261 | 0.7835 |
| opencode_stealth | 109 | 0.8571 | 0.9358 | 0.8947 | 0.8500 | 0.9358 | 0.8908 | 0.8512 | 0.9450 | 0.8957 |
| ouroboros_gigachat | 1238 | 0.9019 | 0.8538 | 0.8772 | 0.8992 | 0.8506 | 0.8742 | 0.8966 | 0.8546 | 0.8751 |
| ouroboros_glm | 100 | 0.6303 | 0.7500 | 0.6849 | 0.5606 | 0.7400 | 0.6379 | 0.5781 | 0.7400 | 0.6491 |
| ouroboros_stealth | 100 | 0.7798 | 0.8500 | 0.8134 | 0.7727 | 0.8500 | 0.8095 | 0.7727 | 0.8500 | 0.8095 |

Ни один класс не «умирает»: максимальная деградация F1 — `ouroboros_glm` 0.6849 → 0.6379 (A), 0.6491 (B)
на 100 строках; `hermes_deepseek` в B даже лучше (+0.013).

### 6.2 `model_family` (6 классов, n = 7542)

| класс | n | P 4d | R 4d | F1 4d | P A | R A | F1 A | P B | R B | F1 B |
|---|---|---|---|---|---|---|---|---|---|---|
| deepseek | 258 | 0.4010 | 0.8953 | 0.5540 | 0.3959 | 0.8992 | 0.5498 | 0.3962 | 0.8953 | 0.5493 |
| gigachat | 6177 | 0.9886 | 0.8716 | 0.9264 | 0.9893 | 0.8698 | 0.9257 | 0.9893 | 0.8706 | 0.9262 |
| glm | 614 | 0.5558 | 0.7378 | 0.6340 | 0.5563 | 0.7248 | 0.6294 | 0.5549 | 0.7248 | 0.6285 |
| kimi | 33 | 0.4833 | 0.8788 | 0.6237 | 0.5000 | 0.8788 | 0.6374 | 0.4915 | 0.8788 | 0.6304 |
| **qwen** | **28** | 0.0659 | **0.2143** (6/28) | 0.1008 | 0.0561 | **0.2143** (6/28) | 0.0889 | 0.0571 | **0.2143** (6/28) | 0.0902 |
| stealth | 432 | 0.6968 | 0.8935 | 0.7830 | 0.6804 | 0.8819 | 0.7681 | 0.6840 | 0.8819 | 0.7705 |

`qwen` (минимальный класс): число верных предсказаний **не изменилось** — 6/28 (recall 0.2143) во всех трёх
прогонах; F1 отличается только за счёт precision (знаменатель меняется на 1–2 предсказания), т.е. шум 28 строк.

### 6.3 `harness` (5 классов, n = 7542)

| класс | n | F1 4d | F1 A | F1 B |
|---|---|---|---|---|
| direct_mcp | 1476 | 0.9942 | 0.9939 | 0.9935 |
| hermes | 1593 | 0.9170 | 0.9141 | 0.9138 |
| openclaw | 1682 | 0.9453 | 0.9414 | 0.9431 |
| opencode | 1312 | 0.9446 | 0.9446 | 0.9446 |
| ouroboros | 1479 | 0.9269 | 0.9261 | 0.9268 |

## 7. Chain-size кластер (Шаг 3.5) — что оставлено и почему

**Оставлена `n_edges`** (в A и в B одинаково). Кластер `|corr| > 0.95` целиком:

| колонка | corr к n_actions | 4d LR imp (bundle/harness/model_family) | 4d LGBM imp (bundle/harness/model_family) | судьба |
|---|---|---|---|---|
| **n_edges** | +0.960498 | — / — / **2.2232** | 901.2 / — / — | **оставлена** |
| n_nodes | +0.966116 | — / — / — | **1479.6** / 366.0 / 303.8 | dropped |
| n_actions | — | — / — / — | — / — / — | dropped |
| xepv_len | +1.000000 (побитово == n_actions) | — / — / — | — / — / — | dropped |
| graph_depth | +0.999955 | — / — / — | — / — / — | dropped |

Внутренние corr кластера: `n_actions~xepv_len` **1.000000**, `n_actions~graph_depth` **0.999955**,
`n_nodes~n_edges` 0.967079, `n_nodes~n_actions` 0.966116, `n_edges~n_actions` 0.960498.

**Важно (факт, а не память):** `n_other_status`, `n_execution_chains`, `n_objects_revisited` в этот кластер
**не входят** — с `n_actions`/`n_edges` у них corr всего 0.45–0.78:

| колонка | corr к n_actions | corr к n_edges | 4d LR imp (b/h/m) | 4d LGBM imp (b/h/m) | кластер / судьба |
|---|---|---|---|---|---|
| n_other_status | +0.595259 | +0.549343 | 1.4783 / — / 1.5308 | 889.0 / 384.8 / 268.4 | singleton — **оставлена** |
| n_execution_chains | +0.584688 | +0.601263 | — / 1.2751 / — | — / — / — | с n_repeat_pairs, n_objects_revisited → dropped |
| n_objects_revisited | +0.585411 | +0.604090 | — / — / — | — / — / — | тот же кластер → dropped |
| n_repeat_pairs | +0.639285 | +0.660022 | — / 1.3512 / 1.4461 | — / — / — | тот же кластер → **оставлена** |
| max_actions_per_object | +0.673413 | +0.780622 | — | 829.2 / — / — | с longest_execution_chain → оставлена |
| longest_execution_chain | +0.675636 | +0.781809 | — | — | тот же кластер → dropped |
| avg_execution_chain_length | +0.452830 | +0.530405 | — | — | singleton — **оставлена** |

Выбор `n_edges` вместо `n_actions`/`n_nodes` — единственный член кластера, попавший в топ-30 4d-LR
(`2.2232` в `model_family_lr_feature_importance.csv`); `n_actions`/`xepv_len`/`graph_depth` в топ-30 4d-LR
отсутствуют, `n_nodes` не входит ни в один 4d-LR топ-30 (но силён в 4d-LGBM: 1479.6).
Число dropped при замене survivor не меняется (кластер из 5 колонок в любом случае даёт 4 dropped).
**Третий прогон с `n_actions` не делался** — решение за заказчиком (см. §9).

## 8. СТОП-ГЕЙТ: проверка условий из ТЗ

| стоп-условие | факт |
|---|---|
| ветка не `final-solution` | ветка `final-solution`, HEAD `a88468be` — ✅ не сработало |
| X_lr_A / X_lr_B не подмножество X = 124 | ⊆ ✅ (90 / 97) |
| NaN/inf | 13 NaN-колонок (те же, что в 4d), новых нет; inf = 0 ✅ |
| фолды ≠ 4d / ≠ 5 | фолды покомпонентно равны `reports/4d/*_folds.json`, 5/5 ✅ |
| fallback group_col на `chain_attempt_id` | не использовался (СТОП-условие в скрипте не сработало) ✅ |
| `n_iter_ >= max_iter` | 0 фолдов из 30 ✅ (максимум 292 при 5000) |
| защищённый файл изменён | md5 168 файлов до/после — 0 расхождений ✅ |
| \|Δ\| ≥ 0.005 | **не сработало**: максимум 0.004254 (bundle/A) ✅ |

## 9. Рекомендация (в отчёт, не действия) и открытые вопросы

1. **По |Δ|:** все шесть Δ лежат в (−0.0043; −0.0012), т.е. строго внутри порога 0.005 и внутри одного σ —
   чистка коллинеарных пар **не меняет картину отчёта** (LR-числа в отзыве и не главные: там LGBM 0.92/0.97/0.73).
   Формально: «чистим, отчёт не меняем, 4d канон».
2. **По выбору A vs B:** правило ТЗ «|Δ| < 0.005 по всем target и в A и в B → берём A (строгий, 0 остатков)»
   выполняется. Но правило ТЗ «A хуже B → СТОП, эскалация» тоже формально срабатывает: A ниже B на `bundle`
   (0.861142 vs 0.864030; A−B = −0.002888) и на `harness` (0.944098 vs 0.944456; −0.000358), выше на
   `model_family` (+0.000342). Все три расхождения — внутри 1σ (σ = 0.008–0.034), т.е. это шум, но
   **асимметрия в пользу B согласована** (2 из 3 target). Рекомендация: **B как «мягкий» вариант не даёт
   преимущества по существу** (7 пар 0.994–1.000 остаются неубранными, включая 2 побитовых дубля), поэтому
   рекомендация агента — **A** (строгая чистка, 0 остаточных пар, честнее для формулировки «убрали
   коллинеарность»), а не «A, потому что он лучше по числам».
3. **Открытый вопрос 1:** финал A vs B (или «оба — A в основной текст, B в Appendix эксперимента»).
4. **Открытый вопрос 2:** survivor в chain-size кластере — `n_edges` (по 4d-LR) vs `n_actions`
   (по смыслу «длина цепочки», побитово == `xepv_len`); третий прогон по ТЗ сейчас **не делался**.

## 10. Артефакты 5a (новые; 4b/4c/4d не перезаписывались)

* `src/agent_traces/lr_collinearity_5a.py` — новый скрипт (LR-only, фолды сверяются с 4d, fallback group-col = СТОП)
* `reports/5a/` — `feature_corr_v3_124.csv`, `collinear_pairs_gt095.csv`, `collinear_clusters.json`,
  `SUMMARY_5A.md`, `protected_md5_check.txt`
* `reports/5a/variant_A/` — `kept_cols.txt` (90), `dropped_cols.txt` (34), `summary.json`,
  `{bundle,harness,model_family}_lr_metrics.json`, `..._lr_confusion.csv`, `..._lr_oof.csv`,
  `..._lr_feature_importance.csv`, `..._folds.json` — 18 файлов
* `reports/5a/variant_B/` — то же (kept 97 / dropped 27) — 18 файлов
* `models/5a/variant_{A,B}/{bundle,harness,model_family}_lr.joblib` — 6 файлов
* `reports/5a/` всего — **41 файл**, `models/5a/` — **6 файлов**
* `PHASE5A_REPORT.md` (этот файл)

Коммиты не делались. `features*.parquet`, `chain_features*.csv`, `actions_with_taxonomy_v2.csv`,
`roles_v2.parquet`, `features_compact_*`, `reports/4b|4c|4d`, `models/4b|4c|4d`, `PHASE4C_REPORT.md`,
`PHASE4D_REPORT.md`, `DOCS_Project/report.tex`, `DOCS_Project/metrics.tex`, `pravki/otzyv*` — не изменялись
(md5 168 файлов до/после совпали; `reports/5a/protected_md5_check.txt`).

## 11. Решение (5a.финал — зафиксировано)

**Финал = Вариант A.**

| параметр | значение |
|---|---|
| X_lr | **90 колонок** |
| dropped | **34** |
| остаточные пары \|corr\| > 0.95 | **0** |
| survivor в chain-size кластере | **`n_edges`** |
| LGBM | не обучался (как и в 5a) |

**Обоснование выбора survivor `n_edges` вместо `n_actions`:**
`n_edges` структурно богаче `n_actions`. Члены кластера `n_actions`/`xepv_len`/`graph_depth`
по факту (см. §7) дублируют друг друга: `n_actions == xepv_len` — **побитово** (corr 1.000000),
`graph_depth ~ n_actions` — 0.999955, поэтому «длина цепочки» в этом кластере уже представлена
избыточно. `n_edges` при том же размере несёт иную семантику — он включает **retry / parallel /
cross_stream** рёбра графа (ср. §«Граф действий»), которых нет у `n_actions`; кроме того, это
единственная колонка кластера, попавшая в топ-30 важностей 4d-LR (`model_family`, 2.2232).
Число dropped при замене survivor не меняется (кластер из 5 колонок → 4 dropped в любом случае).

> Уточнение к формулировке ТЗ: тройка «`n_actions == n_other_status == xepv_len` — дубликаты»
> **не подтверждается** артефактами. По §1: `n_actions == xepv_len` — побитово; `n_other_status`
> **не** дубликат `n_actions` (corr **0.595259**), в chain-size кластер не входит и в A **оставлен**
> (§7). Итоговое решение от этого не меняется: survivor = `n_edges`.

**Вариант B (X_lr = 97, 7 остаточных пар) — в Appendix «эксперименты после отзыва» с Δ-таблицей:**

| target | 4d LR | A (90) | B (97) | Δ(4d−A) | Δ(4d−B) |
|---|---|---|---|---|---|
| bundle | 0.865396 | 0.861142 | 0.864030 | −0.004254 | −0.001366 |
| harness | 0.945680 | 0.944098 | 0.944456 | −0.001582 | −0.001225 |
| model_family | 0.602947 | 0.599954 | 0.599612 | −0.002993 | −0.003335 |

Все шесть \|Δ\| < 0.005 (максимум 0.004254, bundle/A) и внутри одного σ — поэтому **4d остаётся
каноном**, а `report.tex` / `metrics.tex` по этому решению **не меняются** (0.9176 / 0.9754 / 0.7343
LGBM; 0.8654 / 0.9457 / 0.6029 LR; ≈0,92 / ≈0,97 / ≈0,73 — как в отзыве).

**Третий прогон (A со `survivor = n_actions`) не делался** — по решению заказчика.

