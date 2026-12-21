# PHASE 5c — тюнинг LightGBM (nested grouped CV)

- вход: `data/processed/features_v3.parquet` — 7542 строк, **X = 124** колонки (тот же файл, что в 4d)
- модель: **только LightGBM** (LR не тюнился)
- внешние фолды: **1:1 из `reports/4d/<target>_folds.json`** (`StratifiedGroupKFold(5, shuffle=True, random_state=42)`,
  group-col `dataset_task_id`) → сравнение с 4d «в лоб»; fallback group-col не возникал (СТОП-условие в скрипте)
- load-time фильтр классов как в 4d: `bundle=50, harness=50, model_family=10`
- протокол отбора — **nested grouped CV** (СТОП-гейт на честность): для каждого внешнего фолда `k` конфиг
  выбирается по внутренним групповым фолдам (`StratifiedGroupKFold(3, shuffle=True, random_state=42)`)
  на `outer-train_k`; `test_k` в отборе **не участвует**; затем отобранный конфиг фитится на `outer-train_k`
  и оценивается на `test_k`. Итог = mean macro-F1 по 5 внешним фолдам (unbiased nested estimate)
- процедура фита LGBM 1:1 с 4d: ранняя остановка (50 раундов) на **внутреннем group-aware** validation-фолде
  внутри train (`train._inner_val_split`), `class_weight='balanced'` (кроме C9), `random_state=42`
- бюджет: **10 конфигов** (по решению заказчика — в рамках 6–10)

> Окружение: Python 3.13.14, numpy 2.2.6, pandas 2.3.3, **scikit-learn 1.9.1**, duckdb 2.0.1,
> **lightgbm 4.7.0**, joblib 1.6.0; pyarrow нет → чтение parquet через duckdb-фолбэк `train.load_features`.
> Окружение **валидировано**: канон 4d воспроизведён бит-в-бит (max |diff| = 0.0 по всем 6 (target × model)
> комбинациям macro-F1). `sklearn 1.9.1` отсутствовал в кэше как wheel — подложен из uv-архива
> (`archive-v0/5EEskcmudBV6iQnv`), т.к. `sklearn 1.10.0` ломает `train.py`
> (`LogisticRegression(n_jobs=...)` удалён в 1.10).
> Запуск: `PYTHONPATH=$PWD/src python -m agent_traces.lgbm_tuning_5c --target all`.
> Скрипт: `src/agent_traces/lgbm_tuning_5c.py` (новый файл; импортирует `train.py`, не правит его).

**Защищённые артефакты не изменялись**: md5 **177 файлов** (`features*.parquet`, `chain_features*.csv`,
`actions_with_taxonomy_v2.csv`, `roles_v2.parquet`, `features_compact_*`, `reports/4b|4c|4d|5a`,
`models/4b|4c|4d|5a`, `PHASE4D_REPORT.md`, `PHASE5A_REPORT.md`, `pravki/otzyv*`) совпали до/после
(0 расхождений). Ветка `final-solution`; коммитов нет; `report.tex` / `metrics.tex` **не трогались**
(отдельный LaTeX-прогон 5b).

## 1. Пространство поиска (10 конфигов)

| id | num_leaves | lr | n_estimators | min_child_samples | feature_fraction | bagging | l1/l2 | class_weight |
|---|---|---|---|---|---|---|---|---|
| C0_base4d | 31 | 0.05 | 300 | 20 | — | — | — | balanced |
| C1_leaves15 | 15 | 0.05 | 300 | 20 | — | — | — | balanced |
| C2_leaves63 | 63 | 0.05 | 300 | 20 | — | — | — | balanced |
| C3_leaves127 | 127 | 0.05 | 300 | 20 | — | — | — | balanced |
| C4_lr_slow1000 | 31 | 0.02 | 1000 | 20 | — | — | — | balanced |
| C5_lr_fast | 31 | 0.10 | 300 | 20 | — | — | — | balanced |
| **C6_reg_ff_bf** | 63 | 0.03 | 800 | 40 | 0.8 | 0.8 | 1/1 | balanced |
| **C7_subsample** | 31 | 0.05 | 600 | 20 | 0.6 | 0.7 | — | balanced |
| C8_mcs5 | 63 | 0.05 | 600 | 5 | — | — | — | balanced |
| C9_nocw_big | 127 | 0.03 | 1000 | 10 | 0.8 | 0.8 | — | **None** |

`n_jobs=4` (вместо `-1`): на этой машине `-1` даёт переподписку потоков (6.4 с/фит), а 4 потока — 3.3 с/фит
при **идентичных** `best_iteration`/logloss (замер — `bench_lgbm`: C0, bundle fold0). Полный прогон ≈ 45 мин.

## 2. Результаты (nested macro-F1, те же 5 фолдов 4d)

| target | **5c (nested)** | 4d (канон) | **Δ(4d − 5c)** | 5c std | 4d std | 5c top-2 | 4d top-2 | global best |
|---|---|---|---|---|---|---|---|---|
| bundle | **0.920732** | 0.917609 | **−0.003124** | 0.011709 | 0.007952 | 0.990228 | 0.989141 | C7_subsample |
| harness | **0.976011** | 0.975381 | **−0.000630** | 0.005246 | 0.005297 | 0.996286 | 0.994696 | C7_subsample |
| model_family | 0.733821 | 0.734348 | **+0.000527** | 0.026206 | 0.024716 | 0.992843 | 0.993772 | C7_subsample |

**Отрицательный Δ = 5c лучше.** Тюнинг даёт: bundle **+0.0031**, harness **+0.0006**, model_family **−0.0005**
(то есть на самой трудной цели — в пределах шума, даже чуть хуже).

**Классификация выигрыша:** все \|Δ\| < 0.005 (максимум 0.003124, bundle) и **меньше одного σ** в каждом
target (σ = 0.005–0.026). Вывод: **тюнинг гиперпараметров не меняет картину отчёта** — 4d остаётся каноном,
`report.tex`/`metrics.tex` по этому результату не меняются.

### 2.1 Per-fold (test macro-F1)

| target | 4d по фолдам | 5c по фолдам | 5c: trees по фолдам |
|---|---|---|---|
| bundle | 0.9170, 0.9037, 0.9180, 0.9215, 0.9279 | 0.9136, 0.9017, 0.9288, 0.9345, 0.9251 | 124, 92, 119, 110, 109 |
| harness | 0.9824, 0.9693, 0.9740, 0.9807, 0.9705 | 0.9831, 0.9687, 0.9726, 0.9807, 0.9750 | 122, 132, 115, 84, 202 |
| model_family | 0.7503, 0.7092, 0.7397, 0.7036, 0.7689 | 0.7735, 0.7091, 0.7366, 0.7017, 0.7482 | 109, 101, 129, 800, 160 |

Для bundle выигрыш локализован в фолдах 2–3 (+0.011 / +0.013), в фолдах 0–1 — небольшой минус; для
model_family фолд 0 лучше 4d (+0.023), фолд 4 хуже (−0.021) — это и есть шум малых классов.

### 2.2 Отбор конфигов (inner-score, mean по 5 внешним фолдам)

**bundle:** C7_subsample 0.9085 > C6_reg_ff_bf 0.8998 > C5_lr_fast 0.8969 > C0_base4d 0.8966 >
C2 0.8956 > C4 0.8945 > C3 0.8939 > C1 0.8929 > C9 0.8842 > C8_mcs5 0.8773

**harness:** C7_subsample 0.9715 > C6 0.9703 > C9 0.9698 > C3 0.9697 > C2 0.9689 >
{C1, C0, C4, C5} 0.9687 > C8 0.9636

**model_family:** C7_subsample 0.7218 > C1_leaves15 0.7205 > C0_base4d 0.7173 > C6 0.7168 >
C5 0.7159 > C4 0.7151 > C3 0.7129 > C2 0.7117 > C8 0.7046 > C9 0.6948

**Единый глобальный победитель отбора — `C7_subsample`** (num_leaves=31, lr=0.05, `n_estimators=600`,
min_child_samples=20, **`feature_fraction=0.6`**, **`bagging_fraction=0.7`, `bagging_freq=1`**,
class_weight=balanced) на всех трёх целях. В разрезе отдельных внешних фолдов внутри 5c победители
варьируются (bundle — C7 во всех 5 фолдах; harness — C9/C0/C7; model_family — C7/C1/C6), что и объясняет
рост std у bundle (0.0117 против 0.0080 у 4d): nested-протокол честно учитывает нестабильность выбора.

**Содержательно:** выигрыш даёт не «больше деревьев / глубже», а **строчная и признаковая субдискретизация**
(`feature_fraction=0.6`, `bagging_fraction=0.7`) — на 124 коррелированных признаках это снижает дисперсию.
Конфиги «глубже/больше» (C3/C4/C9) и `class_weight=None` (C9) отбор не выигрывают.

## 3. Вывод и рекомендация

1. **Тюнинг LGBM даёт маргинальный, статистически незначимый выигрыш**: bundle +0.0031, harness +0.0006,
   model_family −0.0005. Все \|Δ\| < 0.005 и < 1σ → **4d остаётся каноном**, отчёт
   (`report.tex` / `metrics.tex`, 0.9176 / 0.9754 / 0.7343) **не меняется**.
2. Если позже понадобится «финальная модель» (не CV), разумный кандидат — **`C7_subsample`**
   (`num_leaves=31, lr=0.05, n_estimators≤600, feature_fraction=0.6, bagging_fraction=0.7,
   bagging_freq=1, class_weight='balanced'`, early stopping 50); он выиграл отбор на всех трёх целях.
3. Направление дальнейшего выигрыша — **не гиперпараметры**, а данные/признаки: model_family
   (0.734) упирается в классы, различающиеся только моделью внутри среды (см. §«Анализ ошибок» 4d),
   и в коллинеарные группы признаков (47 пар \|corr\|>0.95 — см. 5a). Более перспективны: чистка/группировка
   признаков, объединение групп (late fusion) и текстовая группа — а не тюнинг бустинга.

## 4. Артефакты 5c (новые; 4b/4c/4d/5a не перезаписывались)

* `src/agent_traces/lgbm_tuning_5c.py` — новый скрипт (LGBM-only, nested grouped CV, folds из 4d,
  fallback group-col = СТОП)
* `reports/5c/` — **19 файлов**:
  * `summary.json` — сводка по трём target (метрики, per-fold, отбор, Δ к 4d);
  * `<target>_lgbm_metrics.json` — nested-метрики (mean/std per-fold, top-2, pooled, `delta_4d_minus_5c`,
    `config_inner_score_mean`, `global_best_config`, `per_fold` с выбранным конфигом и `best_iteration`);
  * `<target>_configs_inner_scores.csv` — inner-score (10 конфигов × 5 фолдов);
  * `<target>_lgbm_confusion.csv`, `<target>_lgbm_oof.csv`, `<target>_lgbm_feature_importance.csv`;
  * `<target>_folds.json` — копия фолдов 4d (провенанс)
* `models/5c/<target>_lgbm_fold{0..4}.txt` — **15** финальных моделей-бустеров (по одному на внешний фолд)
* `PHASE5C_REPORT.md` (этот файл)

Коммиты не делались. `features*.parquet`, `chain_features*.csv`, `actions_with_taxonomy_v2.csv`,
`roles_v2.parquet`, `features_compact_*`, `reports/4b|4c|4d|5a`, `models/4b|4c|4d|5a`, `PHASE4D_REPORT.md`,
`PHASE5A_REPORT.md`, `DOCS_Project/report.tex`, `DOCS_Project/metrics.tex`, `pravki/otzyv*` — не изменялись
(md5 177 файлов до/после совпали).

## 5. Ограничения и честные оговорки

* **Nested-оценка консервативнее** оценки «одного лучшего конфига по тем же 5 фолдам»: отбор на каждом
  фолде свой (и в 5 из 15 случаев победитель не C7), поэтому 5c-число учитывает нестабильность выбора.
  «Оптимистичное» число (фиксированный C7 везде) отдельно **не измерялось** — сравнение с 4d корректно
  именно в nested-постановке.
* **10 конфигов — узкая сетка** (бюджет заказчика). Оптимум мог остаться за её пределами; при этом
  устойчивый лидер (C7, субдискретизация) и монотонность по «сложности» конфигов говорят, что запас мал.
* **`class_weight='balanced'`** оставлен как в 4d для всех конфигов, кроме C9 (проверка гипотезы «веса мешают» —
  подтвердилась: без весов хуже).
* `n_jobs=4` вместо `-1`: влияет только на скорость (идентичные `best_iteration`/logloss замерены).
* `sklearn 1.9.1` (как в 4d) подложен из uv-архива; `lightgbm 4.7.0` — как в 4d.
* Финальная модель на всех данных не обучалась — 5c, как и 4b/4c/4d, это только CV-оценка.


