# PHASE 4c — сводка T1–T5 (обучение на features_v2, честный групповой split)

> Автор сводки: агент. Авто-отчёт самого `train.py` — `PHASE4C_REPORT.md` (в корне).
> Этот файл — честная сводка с числами и зафиксированными отклонениями.

## D1. Окружение (ОТКЛОНЕНИЕ от ТЗ — важно)

Предписанное окружение `PY=/run/host/usr/bin/python3.12` + `PYTHONPATH=/home/lina/.venvs/agent_traces_py312/lib/python3.12/site-packages`
**не содержит** `sklearn`, `lightgbm`, `joblib` (проверено: `import joblib` → `ModuleNotFoundError`; ни одной cp312-сборки sklearn на машине нет).
Проектный `.venv` (py3.13) тоже непригоден: `import pandas`/`import sklearn` → **SIGSEGV** (совпадает с `DOCS_Project/STATUS.md`).

Использовано единственное рабочее окружение, воспроизводящее пины из `DOCS_Project/STATUS.md`
(`numpy<2.3, pandas<3, scikit-learn, duckdb, lightgbm`, **без** `pyarrow` → чтение parquet через duckdb-фолбэк `train.load_features`),
собранное из uv-кэша:

```
PY4C=/usr/bin/python3.13
PYTHONPATH=<uv-cache>/3uH0TM4J4DenLbIR  (pandas  2.3.3)
         :<uv-cache>/rpVvQEcKFTXNpxAr  (numpy   2.2.6)
         :<uv-cache>/5EEskcmudBV6iQnv  (sklearn 1.9.1)
         :<uv-cache>/xT4znmQ5EpzM_Rc3  (scipy   1.18.1)
         :<uv-cache>/_9Z3OZiycANaeYA4  (joblib  1.6.0)
         :<uv-cache>/bDQsvpg7StuHtF-T  (threadpoolctl 3.8.0)
         :<uv-cache>/wpXPy4pOCh7IpYtd  (duckdb  2.0.1)
         :<uv-cache>/3dXb3cI8KFvCFp3n  (lightgbm 4.7.0)
         :<uv-cache>/erukgg-JRSwxIw2Y  (pytz)
         :<uv-cache>/Egw_ci5XBiF-2tN8  (python-dateutil)
         :<uv-cache>/oLuEL_xK1L2NbvKM  (tzdata)
         :<uv-cache>/D9Lurnq8RMWyveVB  (six)
```
Интерпретатор: Python 3.13.14, numpy 2.2.6, pandas 2.3.3, sklearn 1.9.1, lightgbm 4.7.0, joblib 1.6.0, pyarrow отсутствует.

## T1. Правка train.py — одна строка

`git diff src/agent_traces/train.py`:
```
@@ -81,6 +81,7 @@ EXCLUDE_COLS = (
     "xepv_hash",
     "xepv_sequence",
     "status",
+    "is_canary",
 )
```
Больше в `train.py` ничего не менялось.

## T2. Верификация (read-only)

- `features_v2.parquet` = (7542 × 134); загрузка через `train.load_features` (duckdb-фолбэк).
- `EXCLUDE_COLS` = 10 элементов, `is_canary` внутри; в файле `is_canary` — `object` (`'t'`/`'f'`).
- **n_cols_X = 124** (= 120 §1 + 4 extra).
- **missing_vs_§1 = []**; **extra (4)** = `act_other_count`, `act_other_frac`, `subact_unknown_count`, `subact_unknown_frac`.
- Все X-колонки числовые (в этом окружении `full_pass` читается как bool → numeric-check проходит).
- `build_feature_spec(features_v2)` = OK, n = 124.
→ **Гейт T2 пройден** (n_cols_X == 124).

## T3. Запуск

```
python src/agent_traces/train.py --features data/processed/features_v2.parquet --target all \
  --group-col dataset_task_id --reports-dir reports/4c --models-dir models/4c --report PHASE4C_REPORT.md
```
- exit code = **0**; время = **177.7 s**; peak RSS (RUSAGE_CHILDREN) = **≈343.7 MB** (351904 KB).
- group-col резолвился как `dataset_task_id` **без** warning/fallback.
- stderr: только `FutureWarning: 'n_jobs' has no effect since 1.8…` (15×) и
  `LGBMDeprecationWarning: 'eval_set' is deprecated, use 'eval_X'/'eval_y'` (15×) — оба известны/задокументированы.
- LR-warning `n_iter_ >= max_iter` — **НЕТ**.
- Контроль перезаписи: `reports/4b/*`, `models/4b/*`, `data/processed/features.parquet`,
  `data/processed/features_baseline_4b.parquet` — **md5 до/после совпали (unchanged)**.
  Новые каталоги: `reports/4c/` (27 файлов), `models/4c/` (9 файлов), `PHASE4C_REPORT.md` (в корне).

## T4. Результаты

`group_col` в `<target>_folds.json` = **`dataset_task_id`** (все три); `n_splits_requested=5`, `n_splits_applied=5`.
Notes: bundle `[]`, harness `[]`,
model_family `["WARNING: stratification incomplete at n_splits=5: fold 1: классы отсутствуют в test: ['qwen']"]`
(редукции `n_splits` не было).

Classes (после `min_class_samples_target` = bundle 50 / harness 50 / model_family 10):
- bundle: **17** классов (26 → 17; отброшено 9), строк 7371.
- harness: **5** (openclaw 1682, hermes 1593, ouroboros 1479, direct_mcp 1476, opencode 1312).
- model_family: **6** (gigachat 6177, glm 614, stealth 432, deepseek 258, kimi 33, qwen 28) — совпало с ожиданием.

| target | model | macro-F1 mean±std | weighted-F1 mean±std | top-2 (mean) | macro-F1 (pooled) | macro-F1 per fold |
|---|---|---|---|---|---|---|
| bundle | lr | 0.8510 ± 0.0183 | 0.8925 ± 0.0158 | 0.9715 | 0.8476 | [0.8190, 0.8480, 0.8556, 0.8579, 0.8747] |
| bundle | lgbm | 0.9180 ± 0.0089 | 0.9565 ± 0.0063 | 0.9883 | 0.9186 | [0.9207, 0.9003, 0.9239, 0.9217, 0.9233] |
| harness | lr | 0.9396 ± 0.0158 | 0.9395 ± 0.0161 | 0.9822 | 0.9396 | [0.9463, 0.9095, 0.9392, 0.9491, 0.9540] |
| harness | lgbm | 0.9717 ± 0.0065 | 0.9720 ± 0.0063 | 0.9944 | 0.9717 | [0.9742, 0.9601, 0.9734, 0.9800, 0.9710] |
| model_family | lr | 0.5969 ± 0.0252 | 0.8714 ± 0.0038 | 0.9625 | 0.5985 | [0.6011, 0.5593, 0.5851, 0.6022, 0.6365] |
| model_family | lgbm | 0.7352 ± 0.0247 | 0.9669 ± 0.0028 | 0.9928 | 0.7339 | [0.7459, 0.7253, 0.7451, 0.6931, 0.7664] |

Per-class recall (pooled) с recall < 0.5: **только `model_family`/`qwen`** — LR 0.2857, LGBM 0.0000 (ожидаемо: 28 строк/4 задачи, в fold 1 класс в test отсутствует). У bundle/harness таких классов нет.

Confusion top-5 (pooled OOF):
- bundle/lgbm: `opencode_gigachat→hermes_gigachat` 26; `ouroboros_gigachat→hermes_gigachat` 26; `hermes_gigachat→ouroboros_gigachat` 20; `hermes_gigachat→opencode_gigachat` 18; `ouroboros_glm→ouroboros_stealth` 15.
- harness/lgbm: `opencode→hermes` 36; `ouroboros→hermes` 36; `hermes→ouroboros` 31; `hermes→opencode` 23; `openclaw→opencode` 16.
- model_family/lgbm: `glm→gigachat` 43; `glm→stealth` 43; `stealth→glm` 31; `gigachat→glm` 25; `qwen→gigachat` 21.

Feature importance (lgbm, bundle) top-15:
`transition_entropy`, `frac_revisited_actions`, `n_results`, `n_user_messages`, `longest_same_tool_run`,
`frac_X`, `frac_E_to_X`, `n_nodes`, `act_grounding_frac`, `frac_X_to_E`, `frac_planning_thoughts`,
`n_objects`, `xepv_entropy_bigram`, `task_score`, `act_executing_count`.

## T5. Сравнение с baseline 4b (ориентир, не гейт)

| target | 4b lgbm | 4c lgbm | Δ(lgbm) | 4b lr | 4c lr | Δ(lr) |
|---|---|---|---|---|---|---|
| bundle | 0.9315 | 0.9180 | **−0.0135** | 0.9028 | 0.8510 | −0.0518 |
| harness | 0.9892 | 0.9717 | **−0.0175** | 0.9775 | 0.9396 | −0.0379 |
| model_family | 0.7478 | 0.7352 | **−0.0126** | 0.7036 | 0.5969 | −0.1067 |

(макро-F1 = `macro_f1_mean`; ориентиры задания: harness 0.96–0.985, bundle 0.90–0.92, model_family 0.68–0.78 — все три lgbm-числа 4c попадают в диапазоны.)

Причина падения ожидаема: 4b использовал `group_col = chain_attempt_id` (утечка), 4c — честный `dataset_task_id`;
плюс 4c на бо́льшем датасете (7542 / 7371 строк против 4127) и с 3 новыми bundle-классами `*_deepseek`.

Bundle per-class recall: новые deepseek-классы 4c → `direct_mcp_deepseek` 0.9839, `openclaw_deepseek` 0.8871,
`hermes_deepseek` 0.7600 (в 4b этих классов не было). Прочие — в `PHASE4C_REPORT.md` §4;
gigachat-классы в 4c немного ниже 4b, glm/opencode-классы — местами выше.

## Стоп-условия
- `n_cols_X == 124` ✔ (не стоп).
- `group_col` в folds = `dataset_task_id` ✔ (fallback молча не сработал).
- OOM/падения нет ✔; перезаписи 4b нет ✔ (md5 совпали).
- `WARNING: stratification incomplete` (model_family/qwen) — зафиксировано, не стоп; редукции `n_splits` не было.

