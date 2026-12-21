# PHASE 4d — обучение baseline-классификаторов на `features_v3` (LR + LightGBM)

- вход: `data/processed/features_v3.parquet` — 7542 строк, 134 колонки (X = 124)
- group-col: `dataset_task_id` (non-null 7542, uniq 556) — fallback на `chain_attempt_id` **не использовался**
- модели: `lr`, `lgbm`; `random_state = 42`
- CV: `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)`; LR `max_iter=5000`; LGBM `n_estimators=300, learning_rate=0.05, num_leaves=31` + `early_stopping(50)` на внутреннем group-aware val-фолде; `class_weight='balanced'` у обеих
- финальная модель на всех данных НЕ обучалась: 4d — только CV-оценка (как 4b/4c)
- параметры `train.py` — 1:1 с 4c; отличия только в путях: `--features data/processed/features_v3.parquet`, `--reports-dir reports/4d`, `--models-dir models/4d`, `--report PHASE4D_REPORT.md`
- артефакты: `reports/4d/` (27 файлов + авто-отчёт `PHASE4D_TRAIN_AUTO.md`), `models/4d/` (9 файлов)

> Запуск:
> ```
> python src/agent_traces/train.py --features data/processed/features_v3.parquet --target all \
>   --group-col dataset_task_id --reports-dir reports/4d --models-dir models/4d --report PHASE4D_REPORT.md
> ```
> Авто-отчёт `train.py` (`reports/4d/PHASE4D_TRAIN_AUTO.md`) содержит 4b-хардкод в заголовке и §8 (4127 строк / fallback `chain_attempt_id`) — здесь эти места заменены на фактические числа 4d.

## 1. Что изменилось v2 → v3 (`chain_features_v3.csv`)

`chain_features_v3.csv` собран **тем же** parquet-пайплайном и тем же чанкингом, что v2 (`data_postgres/_run_graph_5b_v3.sh`: `--actions-from/--thoughts-from/--metadata-from features_compact_all.parquet`, 11 чанков, `sum_written=7542, sum_skipped=0`), но с фиксом графового слоя. Файл `features_v3.parquet` собран **той же командой, что v2**, с заменой `--chain-features chain_features_v2.csv → chain_features_v3.csv` и `--out → features_v3.parquet`:

```
PYTHONPATH=/home/lina/.venvs/agent_traces_py312/lib/python3.12/site-packages \
  /run/host/usr/bin/python3.12 -u src/agent_traces/build_features.py \
    --chain-features data_postgres/chain_features_v3.csv \
    --actions data_postgres/actions_with_taxonomy_v2.csv \
    --metadata-from data_postgres/features_compact_all.parquet \
    --out data/processed/features_v3.parquet --report /tmp/PHASE4A_v3.md
```

(Команда v2 отличалась только `--chain-features data_postgres/chain_features_v2.csv` и `--out data/processed/features_v2.parquet`. Флаг действий у `build_features.py` — `--actions`; `actions_with_taxonomy_v2.csv` **не пересобирался**.)

Входы совпадают по ключу: `chain_features_v2.csv` и `chain_features_v3.csv` — по 7542 строк × 72 колонок, `chain_attempt_id` uniq = 7542, порядок и имена колонок идентичны, множества id совпадают: True.

**Колонок с изменившимися значениями: 10** (из 71 признаковых колонок):

| колонка | строк изменено | mean v2 | mean v3 |
|---|---|---|---|
| `n_step_switches` | 4101 | 0.0000 | 1.3313 |
| `n_other_status` | 3100 | 41.5308 | 27.6586 |
| `n_errors` | 2401 | 0.0000 | 2.2149 |
| `frac_errors` | 2401 | 0.0000 | 0.0803 |
| `n_success` | 1885 | 0.0000 | 11.6573 |
| `frac_success` | 1885 | 0.0000 | 0.1857 |
| `n_edges` | 1208 | 67.5430 | 68.5028 |
| `n_execution_chains` | 504 | 3.7658 | 3.8807 |
| `avg_execution_chain_length` | 462 | 7.5505 | 7.6812 |
| `longest_execution_chain` | 187 | 13.5955 | 13.8107 |

**Группировка изменений:**

- **9 целевых («мёртвых») колонок** (из `data_postgres/graph_5b_v3_diag.txt`): `n_errors`, `n_running`, `n_success`, `frac_errors`, `frac_running`, `frac_success`, `n_cycles`, `n_parallel_blocks`, `n_step_switches`.
- **4 downstream retry-ребра**: `n_edges`, `n_execution_chains`, `longest_execution_chain`, `avg_execution_chain_length`.
- **производная от того же фикса статусов**: `n_other_status` (в v2 == `n_actions`, т.к. статус не парсился; в v3 — только реально `unknown`).

Фактические изменения по 9 целевым: 5 стали живыми (`n_errors` mean 2.2149, `n_success` 11.6573, `frac_errors` 0.0803, `frac_success` 0.1857, `n_step_switches` 1.3313); 4 остались нулями уже по существу (`n_running`/`frac_running`, `n_cycles`, `n_parallel_blocks` — см. §8).

**Почему downstream (`n_edges` и тройка execution-chain) — ожидаемое восстановление, а не новая механика.**

Статусы действий — суть и рёбра графа, и «исполнительные цепочки». В baseline-выгрузке (`chain_features.csv`, 4127 строк, вход 4a/4b) `n_errors` **варьировался**: mean 0.3307, max 37, ненулевых строк 13.3%; `n_success` mean 4.2418, ненулевых 21.8%; при этом `n_edges` mean 68.4478, `n_execution_chains` 3.0693, `longest_execution_chain` 7.7245, `avg_execution_chain_length` 4.8832. То есть retry-рёбра (повторные E→E-действия после ошибки) в baseline **были**.

В v2 статусный слой сломался: `n_errors = n_success = frac_errors = frac_success = 0` и `n_other_status == n_actions` (проверка: 7542/7542 строк) — поэтому рёбер-повторов стало меньше (`n_edges` mean 67.5430) и исполнительные цепочки укоротились. v3 восстанавливает статусы: `n_other_status(v3)` == сырое число `unknown`-outcome по каждой цепочке (`graph_5b_v3_statusverify.txt`: проверено 7542/7542, несовпало 0; sum `n_other_status` = 208601 = sum raw `unknown`; sum `n_actions` = 313225), а `n_errors + n_success > 0` в 3100 строках. Отсюда рост `n_edges` (67.5430 → 68.5028) и удлинение execution-chain (`longest_execution_chain` 13.5955 → 13.8107). Домены статусов в parquet-источнике — `{confirmed_success: 87919, confirmed_error: 16705, unknown: 208601}` (нет статуса `running`).

Итог: в X фич 4c **9 колонок были константами** (9 «мёртвых»), в X фич 4d констант осталось **4**. Все изменившиеся X-колонки — производные статусов (10 шт.), состав X при этом не менялся (см. §2).

## 2. Спецификация X (124 колонки, состав совпадает с 4c)

X одинаков для всех трёх target: **124** колонок (все числовые: int/float/bool; в train-окружении `full_pass` читается как `boolean`). Исключаются `EXCLUDE_COLS` (10): `bundle`, `harness`, `model_family`, `model_identifier`, `chain_attempt_id`, `dataset_task_id`, `xepv_hash`, `xepv_sequence`, `status`, `is_canary`.

- v3 (4d): X = 124 колонок; v2 (4c): X = 124 колонок;
- множества совпадают: **True**, порядок совпадает: **True** (diff по головам пустой: only-v3 `[]`, only-v2 `[]`);
- причина совпадения: `build_features` не меняет число колонок (те же агрегаты actonomy/subaction из того же `actions_with_taxonomy_v2.csv` + те же 72 chain-колонки).

**Константные колонки X** (нулевая информация для модели):

- 4c (`features_v2`): 9 → `n_errors`, `n_running`, `n_success`, `frac_errors`, `frac_running`, `frac_success`, `n_cycles`, `n_parallel_blocks`, `n_step_switches`
- 4d (`features_v3`): 4 → `n_running`, `frac_running`, `n_cycles`, `n_parallel_blocks`

Именно эти 9 → 4 константы и есть основной «прирост информации» v3 (объяснение нулей — §8).

## 3. Загрузка и load-time фильтрация (4d)

| target | min_class_samples | строк до | классов до | строк после | классов после | отброшено |
|---|---|---|---|---|---|---|
| `bundle` | 50 | 7542 | 26 | 7371 | 17 | 9 |
| `harness` | 50 | 7542 | 5 | 7542 | 5 | 0 |
| `model_family` | 10 | 7542 | 6 | 7542 | 6 | 0 |

- `bundle`, отброшены классы с count < 50: `direct_mcp_stealth` (26), `hermes_qwen` (10), `openclaw_kimi` (18), `openclaw_qwen` (6), `opencode_deepseek` (44), `opencode_kimi` (15), `opencode_qwen` (11), `ouroboros_deepseek` (40), `ouroboros_qwen` (1).

(Фильтр 1:1 с 4c: `bundle=50, harness=50, model_family=10`; `bundle`: 26 → 17 классов, 7371 строка; `harness` 5/7542, `model_family` 6/7542.)

Прочие факты `features_v3.parquet`: строк **7542**, `chain_attempt_id` uniq **7542**, дублей **0**; `dataset_task_id` non-null **7542**, uniq **556**; `is_canary` — **86 / 7456** (t/f; колонка в `EXCLUDE_COLS`, в X не входит); NaN в X — **15 колонок, паттерн побитово идентичен v2** (напр. `n_planning_thoughts` 1041, `chain_completed_fraction` 6870, `task_score` 912, `full_pass` 946 — это и есть источник `SimpleImputer(median)` в LR); inf в X — **0**.

## 4. Split (StratifiedGroupKFold, shuffle=True, random_state=42)

| target | n_splits запрошено | применено | размеры test-фолдов | минимальный класс | count по фолдам |
|---|---|---|---|---|---|
| `bundle` | 5 | 5 | [1463, 1476, 1476, 1478, 1478] | `hermes_deepseek` | [10, 10, 10, 10, 10] |
| `harness` | 5 | 5 | [1510, 1503, 1507, 1508, 1514] | `opencode` | [263, 262, 261, 263, 263] |
| `model_family` | 5 | 5 | [1509, 1504, 1508, 1511, 1510] | `qwen` | [7, 0, 6, 6, 9] |

Заметки split:
- `model_family`: WARNING: stratification incomplete at n_splits=5: fold 1: классы отсутствуют в test: ['qwen']

Индексы фолдов: `reports/4d/<target>_folds.json` (`group_col = dataset_task_id` во всех трёх). **Фолды 4d идентичны 4c** (те же размеры test-фолдов и те же минимальные классы), т.к. группы `dataset_task_id` и метки не менялись — значит все различия 4c↔4d вызваны **только признаками v3**.

## 5. Результаты 4d (CV, mean ± std по фолдам)

| target | model | macro-F1 | weighted-F1 | top-2 accuracy | macro-F1 (pooled OOF) |
|---|---|---|---|---|---|
| `bundle` | `lr` | 0.8654 ± 0.0086 | 0.9027 ± 0.0122 | 0.9765 | 0.8641 |
| `bundle` | `lgbm` | 0.9176 ± 0.0080 | 0.9589 ± 0.0053 | 0.9891 | 0.9181 |
| `harness` | `lr` | 0.9457 ± 0.0152 | 0.9453 ± 0.0156 | 0.9835 | 0.9456 |
| `harness` | `lgbm` | 0.9754 ± 0.0053 | 0.9756 ± 0.0053 | 0.9947 | 0.9754 |
| `model_family` | `lr` | 0.6029 ± 0.0341 | 0.8774 ± 0.0028 | 0.9675 | 0.6036 |
| `model_family` | `lgbm` | 0.7343 ± 0.0247 | 0.9685 ± 0.0022 | 0.9938 | 0.7344 |

### Per-class recall (mean по фолдам), 4c → 4d

**`bundle`** (17 классов):

| класс | 4c LR | 4d LR | Δ LR | 4c LGBM | 4d LGBM | Δ LGBM |
|---|---|---|---|---|---|---|
| `direct_mcp_deepseek` | 0.9833 | 0.9833 | +0.0000 | 0.9833 | 0.9667 | -0.0167 |
| `direct_mcp_gigachat` | 0.9613 | 0.9676 | +0.0063 | 0.9913 | 0.9937 | +0.0024 |
| `direct_mcp_glm` | 0.9139 | 0.9540 | +0.0402 | 0.9220 | 0.9220 | +0.0000 |
| `hermes_deepseek` | 0.9400 | 0.9400 | +0.0000 | 0.7600 | 0.7200 | -0.0400 |
| `hermes_gigachat` | 0.8533 | 0.8563 | +0.0031 | 0.9671 | 0.9656 | -0.0015 |
| `hermes_glm` | 0.8652 | 0.8569 | -0.0083 | 0.8107 | 0.7934 | -0.0173 |
| `hermes_stealth` | 0.9800 | 0.9795 | -0.0005 | 0.9489 | 0.9289 | -0.0200 |
| `openclaw_deepseek` | 0.9513 | 0.9346 | -0.0167 | 0.8885 | 0.8885 | +0.0000 |
| `openclaw_gigachat` | 0.8725 | 0.8866 | +0.0140 | 0.9731 | 0.9775 | +0.0044 |
| `openclaw_glm` | 0.9199 | 0.9609 | +0.0410 | 0.9199 | 0.9365 | +0.0167 |
| `openclaw_stealth` | 0.9395 | 0.9495 | +0.0100 | 0.9079 | 0.9395 | +0.0316 |
| `opencode_gigachat` | 0.9357 | 0.9497 | +0.0141 | 0.9548 | 0.9578 | +0.0030 |
| `opencode_glm` | 0.8265 | 0.8265 | +0.0000 | 0.8697 | 0.8776 | +0.0079 |
| `opencode_stealth` | 0.9373 | 0.9373 | +0.0000 | 0.9092 | 0.9175 | +0.0083 |
| `ouroboros_gigachat` | 0.8328 | 0.8538 | +0.0210 | 0.9629 | 0.9677 | +0.0048 |
| `ouroboros_glm` | 0.7400 | 0.7500 | +0.0100 | 0.7600 | 0.7700 | +0.0100 |
| `ouroboros_stealth` | 0.8600 | 0.8500 | -0.0100 | 0.9400 | 0.9500 | +0.0100 |

**`harness`** (5 классов):

| класс | 4c LR | 4d LR | Δ LR | 4c LGBM | 4d LGBM | Δ LGBM |
|---|---|---|---|---|---|---|
| `direct_mcp` | 0.9864 | 0.9898 | +0.0034 | 0.9959 | 0.9973 | +0.0014 |
| `hermes` | 0.9253 | 0.9259 | +0.0006 | 0.9617 | 0.9674 | +0.0057 |
| `openclaw` | 0.9400 | 0.9405 | +0.0006 | 0.9787 | 0.9786 | -0.0000 |
| `opencode` | 0.9398 | 0.9550 | +0.0152 | 0.9535 | 0.9558 | +0.0023 |
| `ouroboros` | 0.9067 | 0.9175 | +0.0108 | 0.9682 | 0.9770 | +0.0088 |

**`model_family`** (6 классов):

| класс | 4c LR | 4d LR | Δ LR | 4c LGBM | 4d LGBM | Δ LGBM |
|---|---|---|---|---|---|---|
| `deepseek` | 0.8908 | 0.8946 | +0.0038 | 0.9143 | 0.9066 | -0.0077 |
| `gigachat` | 0.8630 | 0.8716 | +0.0086 | 0.9924 | 0.9940 | +0.0016 |
| `glm` | 0.7232 | 0.7378 | +0.0146 | 0.8454 | 0.8567 | +0.0114 |
| `kimi` | 0.8762 | 0.8762 | +0.0000 | 0.7286 | 0.6952 | -0.0333 |
| `qwen` | 0.2556 | 0.1889 | -0.0667 | 0.0000 | 0.0000 | +0.0000 |
| `stealth` | 0.8958 | 0.8934 | -0.0024 | 0.9168 | 0.9143 | -0.0024 |

## 6. Сверка 4c → 4d

### 6.1. Macro/weighted/top-2/pooled (Δ = 4d − 4c)

| target | model | 4c macro-F1 | 4d macro-F1 | Δmacro | 4c wF1 | 4d wF1 | 4c top-2 | 4d top-2 | 4c pooled | 4d pooled | Δpooled |
|---|---|---|---|---|---|---|---|---|---|---|
| `bundle` | `lr` | 0.8510 | 0.8654 | **+0.0143** | 0.8925 | 0.9027 | 0.9715 | 0.9765 | 0.8476 | 0.8641 | +0.0165 |
| `bundle` | `lgbm` | 0.9180 | 0.9176 | **-0.0003** | 0.9565 | 0.9589 | 0.9883 | 0.9891 | 0.9186 | 0.9181 | -0.0005 |
| `harness` | `lr` | 0.9396 | 0.9457 | **+0.0061** | 0.9395 | 0.9453 | 0.9822 | 0.9835 | 0.9396 | 0.9456 | +0.0060 |
| `harness` | `lgbm` | 0.9717 | 0.9754 | **+0.0036** | 0.9720 | 0.9756 | 0.9944 | 0.9947 | 0.9717 | 0.9754 | +0.0036 |
| `model_family` | `lr` | 0.5969 | 0.6029 | **+0.0061** | 0.8714 | 0.8774 | 0.9625 | 0.9675 | 0.5985 | 0.6036 | +0.0051 |
| `model_family` | `lgbm` | 0.7352 | 0.7343 | **-0.0008** | 0.9669 | 0.9685 | 0.9928 | 0.9938 | 0.7339 | 0.7344 | +0.0005 |

Читать так: 4c и 4d — **на одних и тех же фолдах**; различие только в значениях признаков. Изменения макро-F1 — в пределах десятых долей (кроме `bundle/lr` +0.014, см. ниже).

### 6.2. Per-class precision / recall / F1 (pooled OOF) — `bundle` и `model_family`

**`bundle` / `lr`**:

| класс | 4c P | 4c R | 4c F1 | 4d P | 4d R | 4d F1 | ΔP | ΔR | ΔF1 |
|---|---|---|---|---|---|---|---|---|---|
| `direct_mcp_deepseek` | 0.9385 | 0.9839 | 0.9606 | 0.9531 | 0.9839 | 0.9683 | +0.0147 | +0.0000 | +0.0076 |
| `direct_mcp_gigachat` | 0.9790 | 0.9612 | 0.9700 | 0.9879 | 0.9675 | 0.9776 | +0.0088 | +0.0063 | +0.0076 |
| `direct_mcp_glm` | 0.7667 | 0.9127 | 0.8333 | 0.8219 | 0.9524 | 0.8824 | +0.0553 | +0.0397 | +0.0490 |
| `hermes_deepseek` | 0.6812 | 0.9400 | 0.7899 | 0.6438 | 0.9400 | 0.7642 | -0.0373 | +0.0000 | -0.0257 |
| `hermes_gigachat` | 0.8705 | 0.8532 | 0.8618 | 0.8805 | 0.8563 | 0.8682 | +0.0100 | +0.0031 | +0.0064 |
| `hermes_glm` | 0.5707 | 0.8651 | 0.6877 | 0.5806 | 0.8571 | 0.6923 | +0.0100 | -0.0079 | +0.0046 |
| `hermes_stealth` | 0.8739 | 0.9798 | 0.9238 | 0.8739 | 0.9798 | 0.9238 | +0.0000 | +0.0000 | +0.0000 |
| `openclaw_deepseek` | 0.6941 | 0.9516 | 0.8027 | 0.7250 | 0.9355 | 0.8169 | +0.0309 | -0.0161 | +0.0142 |
| `openclaw_gigachat` | 0.9554 | 0.8726 | 0.9121 | 0.9398 | 0.8865 | 0.9124 | -0.0156 | +0.0138 | +0.0002 |
| `openclaw_glm` | 0.8507 | 0.9194 | 0.8837 | 0.8947 | 0.9597 | 0.9261 | +0.0440 | +0.0403 | +0.0423 |
| `openclaw_stealth` | 0.7302 | 0.9388 | 0.8214 | 0.9588 | 0.9490 | 0.9538 | +0.2286 | +0.0102 | +0.1324 |
| `opencode_gigachat` | 0.9254 | 0.9357 | 0.9305 | 0.9384 | 0.9497 | 0.9441 | +0.0130 | +0.0141 | +0.0135 |
| `opencode_glm` | 0.7451 | 0.8261 | 0.7835 | 0.7550 | 0.8261 | 0.7889 | +0.0099 | +0.0000 | +0.0054 |
| `opencode_stealth` | 0.8500 | 0.9358 | 0.8908 | 0.8571 | 0.9358 | 0.8947 | +0.0071 | +0.0000 | +0.0039 |
| `ouroboros_gigachat` | 0.8911 | 0.8328 | 0.8610 | 0.9019 | 0.8538 | 0.8772 | +0.0108 | +0.0210 | +0.0162 |
| `ouroboros_glm` | 0.6435 | 0.7400 | 0.6884 | 0.6303 | 0.7500 | 0.6849 | -0.0132 | +0.0100 | -0.0034 |
| `ouroboros_stealth` | 0.7611 | 0.8600 | 0.8075 | 0.7798 | 0.8500 | 0.8134 | +0.0188 | -0.0100 | +0.0059 |

**`bundle` / `lgbm`**:

| класс | 4c P | 4c R | 4c F1 | 4d P | 4d R | 4d F1 | ΔP | ΔR | ΔF1 |
|---|---|---|---|---|---|---|---|---|---|
| `direct_mcp_deepseek` | 0.9242 | 0.9839 | 0.9531 | 0.9375 | 0.9677 | 0.9524 | +0.0133 | -0.0161 | -0.0007 |
| `direct_mcp_gigachat` | 0.9882 | 0.9913 | 0.9897 | 0.9890 | 0.9937 | 0.9913 | +0.0008 | +0.0024 | +0.0016 |
| `direct_mcp_glm` | 0.9667 | 0.9206 | 0.9431 | 0.9915 | 0.9206 | 0.9547 | +0.0248 | +0.0000 | +0.0116 |
| `hermes_deepseek` | 0.9268 | 0.7600 | 0.8352 | 0.8372 | 0.7200 | 0.7742 | -0.0896 | -0.0400 | -0.0610 |
| `hermes_gigachat` | 0.9405 | 0.9671 | 0.9536 | 0.9418 | 0.9656 | 0.9536 | +0.0013 | -0.0015 | -0.0001 |
| `hermes_glm` | 0.9273 | 0.8095 | 0.8644 | 0.8929 | 0.7937 | 0.8403 | -0.0344 | -0.0159 | -0.0241 |
| `hermes_stealth` | 0.9216 | 0.9495 | 0.9353 | 0.9388 | 0.9293 | 0.9340 | +0.0172 | -0.0202 | -0.0013 |
| `openclaw_deepseek` | 0.9483 | 0.8871 | 0.9167 | 0.9322 | 0.8871 | 0.9091 | -0.0161 | +0.0000 | -0.0076 |
| `openclaw_gigachat` | 0.9781 | 0.9731 | 0.9756 | 0.9824 | 0.9774 | 0.9799 | +0.0044 | +0.0044 | +0.0044 |
| `openclaw_glm` | 0.9194 | 0.9194 | 0.9194 | 0.9355 | 0.9355 | 0.9355 | +0.0161 | +0.0161 | +0.0161 |
| `openclaw_stealth` | 0.9570 | 0.9082 | 0.9319 | 0.9684 | 0.9388 | 0.9534 | +0.0114 | +0.0306 | +0.0214 |
| `opencode_gigachat` | 0.9674 | 0.9548 | 0.9611 | 0.9675 | 0.9578 | 0.9626 | +0.0001 | +0.0030 | +0.0016 |
| `opencode_glm` | 0.8392 | 0.8696 | 0.8541 | 0.8462 | 0.8768 | 0.8612 | +0.0070 | +0.0072 | +0.0071 |
| `opencode_stealth` | 0.9000 | 0.9083 | 0.9041 | 0.8850 | 0.9174 | 0.9009 | -0.0150 | +0.0092 | -0.0032 |
| `ouroboros_gigachat` | 0.9536 | 0.9628 | 0.9582 | 0.9599 | 0.9677 | 0.9638 | +0.0063 | +0.0048 | +0.0056 |
| `ouroboros_glm` | 0.8941 | 0.7600 | 0.8216 | 0.9059 | 0.7700 | 0.8324 | +0.0118 | +0.0100 | +0.0108 |
| `ouroboros_stealth` | 0.8624 | 0.9400 | 0.8995 | 0.8716 | 0.9500 | 0.9091 | +0.0092 | +0.0100 | +0.0096 |

**`model_family` / `lr`**:

| класс | 4c P | 4c R | 4c F1 | 4d P | 4d R | 4d F1 | ΔP | ΔR | ΔF1 |
|---|---|---|---|---|---|---|---|---|---|
| `deepseek` | 0.3932 | 0.8915 | 0.5457 | 0.4010 | 0.8953 | 0.5540 | +0.0079 | +0.0039 | +0.0083 |
| `gigachat` | 0.9878 | 0.8630 | 0.9212 | 0.9886 | 0.8716 | 0.9264 | +0.0008 | +0.0086 | +0.0052 |
| `glm` | 0.5435 | 0.7231 | 0.6205 | 0.5558 | 0.7378 | 0.6340 | +0.0124 | +0.0147 | +0.0135 |
| `kimi` | 0.4754 | 0.8788 | 0.6170 | 0.4833 | 0.8788 | 0.6237 | +0.0079 | +0.0000 | +0.0066 |
| `qwen` | 0.0684 | 0.2857 | 0.1103 | 0.0659 | 0.2143 | 0.1008 | -0.0024 | -0.0714 | -0.0095 |
| `stealth` | 0.6850 | 0.8958 | 0.7763 | 0.6968 | 0.8935 | 0.7830 | +0.0118 | -0.0023 | +0.0066 |

**`model_family` / `lgbm`**:

| класс | 4c P | 4c R | 4c F1 | 4d P | 4d R | 4d F1 | ΔP | ΔR | ΔF1 |
|---|---|---|---|---|---|---|---|---|---|
| `deepseek` | 0.9183 | 0.9147 | 0.9165 | 0.9286 | 0.9070 | 0.9176 | +0.0103 | -0.0078 | +0.0011 |
| `gigachat` | 0.9860 | 0.9924 | 0.9892 | 0.9863 | 0.9940 | 0.9902 | +0.0003 | +0.0016 | +0.0010 |
| `glm` | 0.8842 | 0.8453 | 0.8643 | 0.8900 | 0.8567 | 0.8730 | +0.0059 | +0.0114 | +0.0087 |
| `kimi` | 0.7273 | 0.7273 | 0.7273 | 0.7419 | 0.6970 | 0.7188 | +0.0147 | -0.0303 | -0.0085 |
| `qwen` | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | +0.0000 | +0.0000 | +0.0000 |
| `stealth` | 0.8959 | 0.9167 | 0.9062 | 0.8998 | 0.9144 | 0.9070 | +0.0038 | -0.0023 | +0.0008 |

### 6.3. Метрики, где Δ в пределах шума (|Δ| < 0.005)

По макро-F1 (mean по фолдам):

- `bundle`/lgbm macro_f1_mean: Δ = -0.00035
- `harness`/lgbm macro_f1_mean: Δ = +0.00364
- `model_family`/lgbm macro_f1_mean: Δ = -0.00082

По per-class recall (|Δ| < 0.005):

- `bundle`/lr: `direct_mcp_deepseek`, `hermes_deepseek`, `hermes_gigachat`, `hermes_stealth`, `opencode_glm`, `opencode_stealth`
- `bundle`/lgbm: `direct_mcp_gigachat`, `direct_mcp_glm`, `hermes_gigachat`, `openclaw_deepseek`, `openclaw_gigachat`, `opencode_gigachat`, `ouroboros_gigachat`
- `harness`/lr: `direct_mcp`, `hermes`, `openclaw`
- `harness`/lgbm: `direct_mcp`, `openclaw`, `opencode`
- `model_family`/lr: `deepseek`, `kimi`, `stealth`
- `model_family`/lgbm: `gigachat`, `qwen`, `stealth`

### 6.4. Confusion / разбивка ошибок (bundle, lgbm, pooled OOF)

- **4c**: всего ошибок 318; внутри одного harness 131 (41.2%); внутри одной model_family 157 (49.4%); прочие 30 (9.4%).
- **4d**: всего ошибок 300; внутри одного harness 126 (42.0%); внутри одной model_family 140 (46.7%); прочие 34 (11.3%).


**4c** — top-5 пар ошибок: `opencode_gigachat`→`hermes_gigachat` 26; `ouroboros_gigachat`→`hermes_gigachat` 26; `hermes_gigachat`→`ouroboros_gigachat` 20; `hermes_gigachat`→`opencode_gigachat` 18; `ouroboros_glm`→`ouroboros_stealth` 15.

**4d** — top-5 пар ошибок: `ouroboros_gigachat`→`hermes_gigachat` 25; `opencode_gigachat`→`hermes_gigachat` 24; `hermes_gigachat`→`opencode_gigachat` 19; `hermes_gigachat`→`ouroboros_gigachat` 19; `ouroboros_glm`→`ouroboros_stealth` 14.

Top-5 feature importance (`bundle`/`lgbm`, mean по фолдам) — 4c → 4d:

| # | 4c | 4d |
|---|---|---|
| 1 | `transition_entropy` (2178) | `transition_entropy` (1856) |
| 2 | `frac_revisited_actions` (2076) | `frac_revisited_actions` (1764) |
| 3 | `n_results` (1840) | `longest_same_tool_run` (1623) |
| 4 | `n_user_messages` (1833) | `act_grounding_frac` (1507) |
| 5 | `longest_same_tool_run` (1817) | `frac_planning_thoughts` (1500) |
| 6 | `frac_X` (1766) | `n_nodes` (1480) |
| 7 | `frac_E_to_X` (1725) | `n_user_messages` (1458) |
| 8 | `n_nodes` (1679) | `frac_E_to_X` (1432) |
| 9 | `act_grounding_frac` (1673) | `n_results` (1392) |
| 10 | `frac_X_to_E` (1524) | `xepv_entropy_bigram` (1383) |

## 7. Sanity: статусные признаки в X (обязательный контроль «не 0»)

| признак | `features_v2` (4c) | `features_v3` (4d) | baseline `chain_features.csv` |
|---|---|---|---|
| `n_errors` | 0.0000 | **2.2149** | 0.3307 |
| `n_success` | 0.0000 | **11.6573** | 4.2418 |
| `frac_errors` | 0.0000 | **0.0803** | 0.0411 |
| `frac_success` | 0.0000 | **0.1857** | 0.1577 |

В 4c эти колонки были **строго нулевыми** (мёртвая статусная разметка); в 4d они живые (`n_errors` max 121, `n_success` max 492) — контроль пройден, признаки не вырождены.

## 8. known-constants: почему `n_running` / `frac_running` / `n_cycles` / `n_parallel_blocks` = 0

Эти 4 колонки остаются константами и в 4c, и в 4d — это **корректные нули, а не баг**:

- **`n_running` / `frac_running` = 0.** В parquet-источнике (`features_compact_all.parquet`) домен outcome-статусов — только `confirmed_success` (87 919), `confirmed_error` (16 705) и `unknown` (208 601); статуса `running`/in-progress там **нет** (`data_postgres/graph_5b_v3_statusverify.txt`). Проверка инварианта: `n_errors + n_success + n_other_status == n_actions` для всех 7542 строк, разницы (bucket `unknown` из None-статусов) — 0.
- **`n_cycles` = 0.** Парсер графа строит путь по объектам и не детектирует цикл в смысле возврата к уже пройденному узлу с повтором рёбер; колонка рассчитана, просто триггеров нет.
- **`n_parallel_blocks` = 0.** Параллельные (ветвящиеся) блоки в трейсах харнессов не встречаются: выполнение строго последовательное (см. `branching_max`, `n_sessions` — живые).

Важно: baseline `chain_features.csv` (другой, SQL-путь) давал `n_running` mean 23.1495 (75 % строк) и `n_parallel_blocks` 0.2329 — там статусная модель была иной. В parquet-пайплайне таких статусов нет, поэтому 0 — правильная константа. Практический эффект: 4 колонки X не несут информации (в 4c их было 9).

## 9. Ограничения

- **`model_family`** — DERIVED из `model_identifier` (regex-fallback `MODEL_FAMILY_RULES`): в `chain_features_v3.csv` колонки нет, `--metadata-from` отдаёт только `dataset_task_id`/`is_canary`.
- **`qwen`: 28 строк / 4 задачи** — минимальный класс `model_family`; в fold 1 класс в test отсутствует (`stratification incomplete`) — предупреждение ожидаемое (как в 4c), не СТОП. Pooled recall: LR **0.2143** (6/28), LGBM **0.0000** (0/28) — в 4c было 0.2857 (8/28) и 0.0000; разница в 2 верных предсказаниях на 28 строках, т.е. шум малого класса.
- **NaN в X** — 15 колонок (thoughts/step-производные), паттерн **идентичен v2** (0 новых NaN): LR импьютит медианой (`SimpleImputer`), LGBM обрабатывает NaN нативно. `inf` — 0.
- Ранняя остановка LGBM — на внутреннем group-aware validation-фолде внутри train; test-фолд для неё **не** используется.
- Гиперпараметры НЕ тюнились (baseline); `is_canary` в X **не** входит (исключён, `EXCLUDE_COLS`), канареечные строки не взвешивались.
- sklearn ≥ 1.7: `multi_class` у `LogisticRegression` удалён — используется мультиномиальный режим `lbfgs` по умолчанию (поведение эквивалентно).
- LR-warning `n_iter_ >= max_iter` — **отсутствует** (stderr: 0 вхождений); из stderr только известные `FutureWarning` (sklearn n_jobs, 15×) и `LGBMDeprecationWarning` (`eval_set`, 15×).

## 10. HONEST-ветка (честный групповой split)

- split — `StratifiedGroupKFold` по **`dataset_task_id`** (556 групп): попытки одной задачи не могут попасть одновременно в train и test; fallback на `chain_attempt_id` **не срабатывал** (`resolve_group_col` вернул `('dataset_task_id', None)`, в `folds.json` `group_col="dataset_task_id"` во всех трёх target).
- 5 фолдов у всех target — редукции `n_splits` не было; фолды 4c и 4d совпадают покомпонентно, поэтому сравнение 4c↔4d — парное (один и тот же split, разные признаки).
- `is_canary` учтён (исключён из X), но канареечные строки остаются в выборке — их 86 из 7542 (1.1 %), влияния на фолды не проверяли.
- Финальная модель на всех данных не обучалась; метрики — только CV.

## 11. Артефакты

- `data/processed/features_v3.parquet` (7542 × 134; X = 124)
- `reports/4d/` — `*_folds.json`, `*_{lr,lgbm}_metrics.json`, `*_confusion.csv`, `*_oof.csv`, `*_feature_importance.csv` (27 файлов) + `PHASE4D_TRAIN_AUTO.md` (сырой авто-отчёт)
- `models/4d/` — `*_{lr,lgbm}.joblib`, `*_lgbm_fold0.txt` (9 файлов)
- `PHASE4D_REPORT.md` (этот файл)

**Защищённые артефакты не изменялись**: `features.parquet`, `features_baseline_4b.parquet`, `features_v2.parquet` (md5 `7ef9453538e93eae1b5643e1367f0d36` до и после), `chain_features_v2.csv`, `chain_features_v3.csv` (только чтение), `chain_features.csv`, `CSV/actions_with_taxonomy.csv`, `roles_v2.parquet`, `features_compact_*`, `reports/4b`, `models/4b`, `reports/4c`, `models/4c` — md5 всех файлов совпали до/после. Коммиты не делались.
