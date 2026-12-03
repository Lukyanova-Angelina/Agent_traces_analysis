# BASELINE_PLAN — фаза 1 (план базовой классификации)

Раздел 6 отчёта фазы 1. Учтены финальные решения Q2 (цели) и Q3 (фильтр/канарейки).
Объект классификации — попытка цепочки (`chain_attempt_id`). К БД не подключались; SQL ниже — предложения.

## 1. Финальный фильтр выборки (Q3)

**Фильтр = только `valid_for_scoring IS TRUE`.** `is_canary` НЕ исключаем:
- распределение canary равномерно (0.7–2.3% на каждом харнесе);
- `is_canary` используется как ковариата;
- отдельная валидация качества на canary-подмножестве.

```sql
-- объёмы по harness × valid × canary (сводка уже есть в experiments/run_output/explore.txt)
SELECT harness, valid_for_scoring, is_canary, count(*) AS n
FROM v_chain_attempts GROUP BY 1,2,3 ORDER BY 1,2,3;

-- рабочий срез baseline
SELECT chain_attempt_id, dataset_task_id, harness, model_family, model_identifier,
       is_canary, task_score, full_pass
FROM v_chain_attempts
WHERE valid_for_scoring IS TRUE;
```

## 2. Цели (Q2) — два независимых трека

| Трек | Target | Классы | Обоснование |
|---|---|---|---|
| A | `harness` | 5: openclaw, opencode, hermes, ouroboros, direct_mcp | объёмы валидных достаточны (703–1630); парный дизайн (одна задача во всех 5 средах) |
| B | `model_family` | `GigaChat-3.5`, `stealth-ox-alpha`, `glm`, `остальное` | у прочих семейств < 5 примеров на связку |

- Связку `harness × model` как единый класс **не берём**: кроме `GigaChat-3.5-432B-A28B` почти все комбинации < 5–30 примеров. Зафиксировать как **gap и открытый вопрос** (см. STATE).
- Успех/неуспех (`task_score`, `full_pass`) — **доп. анализ**, не основной baseline (различаются исторические методики; числовой `task_score` есть у ~4 903 попыток).

Данные по срезу (из `explore.txt`, `valid_for_scoring=TRUE AND is_canary=FALSE`): openclaw 1630, opencode 1283, hermes 1119, ouroboros 745, direct_mcp 703; `unknown` — 0 валидных (все `NULL`).
По моделям резко доминирует `GigaChat-3.5-432B-A28B` (≈988–1244 на каждый из 5 харнесов), далее `stealth/ox-alpha` ~99–109, `glm-5.3-flash` 43–61, `glm-5.2` ~30, остальные — единицы.

## 3. Признаки

Старт — **таксономия** (распределение `actonomy`/`subaction`/`coala` по попытке: доли, энтропия переходов). Затем + **граф** (`chain_features.csv`): структурные метрики. CPA — **отдельным слоем**, проверять прирост через late fusion (`classification/classification.md` §5), не в стартовом baseline.
`action_source` в фичи не идёт (метаданные).

## 4. Train/test

Групповое разбиение по **`dataset_task_id`** (GroupKFold/GroupShuffleSplit) — критично: одна задача прогоняется во всех 5 средах, иначе утечка.

## 5. Метрика и дисбаланс

macro-F1 (основная) + balanced accuracy + per-class recall; class weights / focal loss; стратификация классов в фолдах; canary — отдельный валидационный срез/ковариата.

## 6. Что сначала починить (только блокеры)

1. Фильтр `valid_for_scoring IS TRUE` во всех выборках.
2. Fallback ключей аргументов `command`/`cmd`/`script`/JSON-строки.
3. Извлечение `content` как блоков; `tool_use`-only и не-текстовый `content` → `Empty`, не `Other`.
4. (подтверждено) фильтр `stream_kind='native'` для действий **не нужен** — `v_agent_trace_actions` дедуплицирован.

## 7. Минимум данных и чего не хватает

- Для трека A (harness) данных достаточно.
- Для трека B (model_family) и для «успех/неуспех» — мало; много `NULL valid_for_scoring`; 1 441 попытка без харнеса; 10 656 без явного формата.
- Не хватает: воспроизводимости признаков после фильтров; отдельного источника «мыслей» для openclaw (gap).

## 8. SQL-предложения (не выполнялись)

```sql
-- связки harness × model (валидные)
SELECT harness, model_identifier, count(*) AS n
FROM v_chain_attempts
WHERE valid_for_scoring IS TRUE
GROUP BY 1,2 ORDER BY harness, n DESC;

-- парная стратификация по задачам
SELECT dataset_task_id, count(DISTINCT harness) AS n_harness
FROM v_chain_attempts
WHERE valid_for_scoring IS TRUE
GROUP BY 1 ORDER BY n_harness DESC;

-- метрики по срезам
SELECT harness, is_canary, selected_attempts, valid_attempts, model_errors,
       model_failures, unknown_scores, mean_known_task_score, mean_known_full_pass
FROM v_harness_metrics;
```
