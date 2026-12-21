# PHASE 5d — аудит X=124 и схема группировки/чистки (НА РЕВЬЮ)

> Статус: **предложение, обучение НЕ запускалось.** Схема п.2 согласуется с заказчиком
> до запуска (как требует ТЗ). Ветка `final-solution`, HEAD `a88468be`. Отчёт
> (`report.tex` / `metrics.tex`) и `otzyv_*` не трогаются.

## 0. Контекст и вход

- вход: `data/processed/features_v3.parquet` — 7542 строки, 134 колонки, **X = 124**
  (тот же файл, что в 4d и 5c). Скрипт аудита: `src/agent_traces/feature_groups_5d.py`.
- окружение 5d = окружение 4d/5c: Python 3.13.14, numpy 2.2.6, pandas 2.3.3,
  **scikit-learn 1.9.1**, duckdb 2.0.1, **lightgbm 4.7.0**, joblib 1.6.0
  (`/tmp/v5c/venv`; канон 4d воспроизведён в 5c бит-в-бит).
- CV: `StratifiedGroupKFold(5, shuffle=True, random_state=42)`, group-col `dataset_task_id`,
  фолды берутся 1:1 из `reports/4d/<target>_folds.json`; fallback запрещён (СТОП).
- load-time фильтр классов как в 4d: `bundle=50, harness=50, model_family=10`.
- модели: **LR** и **LGBM** с параметрами 4d (не тюнятся).

## 1. Аудит X = 124 (факты)

Артефакты: `reports/5d/feature_audit_124.csv`, `feature_groups_summary.csv`,
`collinear_pairs_gt095.csv`.

### 1.1. Смысловые группы (по префиксу/семантике)

| группа | кол-во | колонки (кратко) | флаги |
|---|---|---|---|
| `tax_act` | 18 | `act_{9 таксономий}_{count,frac}` (deciding/evaluating/executing/grounding/learning/memory/other/planning/retrieval) | 9 `count` + 9 `frac`, `frac` sum=1.0 |
| `tax_subact` | 40 | `subact_{20}_{count,frac}` | 20 `count` + 20 `frac`, `frac` sum=1.0 |
| `graph_size` | 11 | `n_nodes,n_edges,n_actions,n_cycles,graph_depth,branching_mean,branching_max,n_parallel_blocks,n_sessions,xepv_len,n_xepv_bigrams` | **2 константы** |
| `graph_chains_repeat` | 9 | `n_repeat_pairs,n_repeat_excess,n_objects,n_objects_revisited,max_actions_per_object,n_same_object_edges,n_execution_chains,longest_execution_chain,avg_execution_chain_length` | — |
| `transitions` = `nodetype_frac`+`transition_frac` | 4+7=11 | `frac_{X,E,P,V}`; `frac_{E,V,X,P}_to_{E,V,X,P}` (7) | — |
| `outcome_completion` = `outcome_status`+`completion` | 7+6=13 | `n\_{errors,running,success,other_status}`, `frac\_{errors,running,success}`; `n_step_switches,expected_step_count,completed_step_count,chain_completed_fraction,full_pass,task_score` | **2 константы**, 4 col с NaN |
| `entropy_tools` = `entropy_novelty`+`tools` | 4+5=9 | `longest_same_tool_run,frac_revisited_actions,transition_entropy,xepv_entropy_bigram`; `n_results,n_unique_tools,n_actions_without_result,frac_actions_without_result,n_other_tools` | — |
| `messages_thoughts` | 13 | `n_thoughts,n_user_messages,n_assistant_messages,n_{6}_thoughts,frac_{4}_thoughts` | 11 col с NaN |

Сумма: 18+40+11+9+13+9+13 = **124** (unassigned = 0). В 5-групповом coarsening
`tax_act`+`tax_subact` = 58 (см. §2, вариант B).

### 1.2. Константы (nunique = 1) — 4

`n_running`, `frac_running`, `n_cycles`, `n_parallel_blocks` (все строго 0; известные
«корректные нули» 4d §8: нет статуса `running`, циклов и параллельных блоков нет).

### 1.3. Near-zero variance

- **строгих NZV (std ≤ 1e-6, не константы): 0**;
- «разреженные» (std < 0.05, `frac_zeros ≥ 0.99`) — ~18 колонок, в основном `tax_subact`
  (`subact_accepting_rejecting_*`, `subact_formulating_workflows_*`, `subact_modifying_plans_*`,
  `subact_executing_debug_*`, `subact_with_other_agents_*`, `subact_reading_memory_*`, ...)
  и `tax_act` (`act_deciding_*`, `act_memory_*`, `act_learning_*`), плюс редкости
  `frac_V_to_E`, `frac_E_to_V`. Это **не** константы (2–30 уникальных значений) — в чистку
  по умолчанию **не** включаем (риск потерять редкий сигнал); см. §3 (опция NVZ-drop).

### 1.4. Побитовые дубли — 7 групп, 13 колонок

| группа дублей | кандидат-дубль |
|---|---|
| `n_actions` ≡ `xepv_len` | 1 лишняя |
| `act_evaluating_frac` ≡ `frac_V` | 1 |
| `act_learning_count` ≡ `subact_updating_reasoning_count` | 1 |
| `act_learning_frac` ≡ `subact_updating_reasoning_frac` | 1 |
| `act_other_count` ≡ `subact_unknown_count` | 1 |
| `act_other_frac` ≡ `subact_unknown_frac` | 1 |
| `n_running` ≡ `frac_running` ≡ `n_cycles` ≡ `n_parallel_blocks` | все константы (уже в §1.2) |

### 1.5. Пары `|corr| > 0.95`

47 пар → 25 связных кластеров → 59 колонок (переиспользовано из 5a:
`reports/5a/feature_corr_v3_124.csv`, `collinear_clusters.json`). Пары 0.90–0.95 (6 шт.) —
не трогаем (как в 5a).

## 2. Схема группировки (G групп)

Для **late fusion** группы должны быть смысловыми и не слишком большими. Два варианта:

**Вариант A — 7 групп (предлагается):**
`tax_act(18)`, `tax_subact(40)`, `graph(20)`, `transitions(11)`,
`outcome_completion(13)`, `entropy_tools(9)`, `messages_thoughts(13)` = 124.

**Вариант B (coarser) — 5 групп:** `taxonomy(58)`, `graph(20)`, `transitions(11)`,
`outcome_completion(13)`, `entropy_tools(9)`+`messages_thoughts(13)→text(22)` = 124.

## 3. Схема чистки

Два уровня (применяются и в single-model, и как база для группировки):

| набор | правило | \|X\| | состав |
|---|---|---|---|
| **X_dedup** | X − 4 константы − 6 лишних побитовых дублей | **114** | коллинеарность сохранена |
| **X_clean** | X_dedup − остаток коллинеарных кластеров (схема 5a-A: survivor `n_edges`, act-уровень и т.п.) | **86** | остаточных пар `|corr|>0.95` = **0** |

X_clean = `5a variant_A kept_cols.txt` (90) минус 4 константы = **86 колонок**
(проверено: residual-пар 0). По группам X_clean: `tax_act`16, `tax_subact`20, `graph`10,
`transitions`10, `outcome_completion`9, `entropy_tools`9, `messages_thoughts`12.

**Опция NVZ-drop (по флагу):** дополнительно выбросить ~18 «разреженных» колонок
(std<0.05). По умолчанию **выключено** (нужно согласование — риск потерять редкий сигнал).

## 4. План прогона (≤ 8 конфигов, ≤ 30 мин)

Референс — канон **4d** (тот же split, уже посчитан): LGBM `0.917609 / 0.975381 / 0.734348`,
LR `0.865396 / 0.945680 / 0.602947`; mean(3): LGBM 0.875779, LR 0.804674. Заново 4d **не гоняем**.

| id | что | модель | X / группы |
|---|---|---|---|
| C1 | single-model, X_dedup | LGBM(4d) | X=114 |
| C2 | single-model, X_dedup | LR(4d) | X=114 |
| C3 | single-model, X_clean | LGBM(4d) | X=86 |
| C4 | single-model, X_clean | LR(4d) | X=86 |
| C5 | late fusion, **mean prob** | LGBM(4d) по группам | группы A (7) на X_clean |
| C6 | late fusion, **stacking** (meta-LR) | LGBM(4d) по группам | группы A (7) на X_clean |
| C7 | late fusion, mean prob | LR(4d) по группам | группы A (7) на X_clean |
| C8 | late fusion, stacking (meta-LR) | LR(4d) по группам | группы A (7) на X_clean |

- C1/C2 (dedup) — изолируют вклад дедупликации vs полной чистки; при нехватке времени
  их можно снять (бюджет ≤8 с запасом).
- **Fusion-детали:** каждый per-group модель фитится на тех же outer-train/outer-test;
  `mean prob` = усреднение `predict_proba` по группам (классы выровнены); `stacking` =
  meta-LR (multinomial, max_iter=5000, balanced) поверх конкатенации per-group OOF-вероятностей,
  собранных **inner grouped CV (StratifiedGroupKFold(3, rs=42))** внутри outer-train (без утечки test).
- **Метрики:** macro-F1 mean по 5 фолдам на каждый target; сравнение с 4d по тому же
  семейству модели (C*_lgbm ↔ 4d lgbm, C*_lr ↔ 4d lr).

**STOP-гейт:** если любой конфиг даёт `|Δ| > 0.005` vs 4d (по любому target) → стоп,
эскалация; 4d остаётся каноном, результат — в Appendix. Плюс контроль: фолды ≡ 4d,
fallback group-col не сработал, LR `n_iter_ < max_iter`.

## 5. Защита и артефакты

- md5 защищённых файлов (`features*.parquet`, `chain_features*.csv`, `actions_with_taxonomy_v2.csv`,
  `roles_v2.parquet`, `features_compact_*`, `reports/4b|4c|4d|5a|5c`, `models/4b|4c|4d|5a|5c`,
  `PHASE4D_REPORT.md`, `PHASE5A_REPORT.md`, `PHASE5C_REPORT.md`, `DOCS_Project/report.tex`,
  `DOCS_Project/metrics.tex`, `pravki/otzyv*`) — снимаем до/после, 0 расхождений.
- новые артефакты: `reports/5d/`, `models/5d/`, `PHASE5D_REPORT.md`. Коммитов нет.
- после прогона — `grep` по `report.tex`/`metrics.tex` на `0.9176 / 0.9754 / 0.7343 / ≈0,92 / ≈0,97 / ≈0,73`
  (не менялись).

## 6. Вопросы на согласование

1. Схема группировки: **A (7 групп)** или **B (5 групп)**?
2. Состав групп `transitions`/`outcome_completion`/`entropy_tools` — ок?
3. Оставляем ли C1/C2 (X_dedup) в бюджете 8?
4. Опция NVZ-drop — включать ли отдельным конфигом (вышел бы за 8) или выключена?

