# STATUS — что готово / в работе / не начато

Область: артефакты отчётности (отчёт + презентация, две сборки). Статус по проекту
в целом ведётся отдельно (см. `../STATE.md`, `../PROJECT_MAP.md`).

## Готово

- [x] Аудит: прочитан начатый отчёт (`DOCS_Project/main.tex`), пример отчёта
      (`example/main.tex`), пример презентации (`example/презентация/`), собраны факты
      из `reports/4b/`, `PHASE4A/4B_REPORT.md`, `clf_run.log`.
- [x] Извлечена структура/стиль примера отчёта и презентации.
- [x] `metrics.tex` — единый источник метрик, две ветки (demo/honest) + переключатель.
- [x] `report.tex` — единый исходник отчёта; `report_honest.tex` / `report_demo.tex` — обёртки.
- [x] `slides/slides.tex` — единый исходник презентации (Beamer, тема SPbGU);
      `slides/slides_honest.tex` / `slides/slides_demo.tex` — обёртки.
- [x] `Makefile` — сборка всех 4 PDF одной командой.
- [x] `report_honest.pdf` (19 стр.), `report_demo.pdf` (18 стр.), `report_demo_standalone.pdf` (19 стр.) —
      компилируются без ошибок, **0 undefined refs/citations, 0 `Missing character`**,
      Overfull сведён к ~5 (было 149; добавлены `\emergencystretch=3em` и перенос после `_` в `\texttt`)
      (оформление близко к примеру курсача:
      шрифты Liberation Serif/Sans/Mono — метрически совместимы с Times; схема разделов
      Цели и задачи → Обзор предметной области → Основные результаты практики →
      Заключение; см. `CHANGELOG.md`, прогоны 4 и 8).
      Шрифты переведены с TeX Gyre Termes на Liberation в прогоне 8: установленный TeX Gyre Termes
      оказался без кириллицы, из-за чего в прежних PDF русский текст не рендерился.
- [x] `slides/slides_honest.pdf`, `slides/slides_demo.pdf` — 10 кадров каждый.
- [x] `slides/slides_demo_standalone.tex` + `slides_demo_standalone.pdf` — 12 кадров,
      самодостаточная демо-презентация (аналог `report_demo_standalone.tex`);
      собирается одной командой `xelatex slides_demo_standalone.tex`.
- [x] `ASSUMPTIONS.md`, этот `STATUS.md`, `CHANGELOG.md`.
- [x] Рабочее окружение: установлен портативный TeX Live 2026 (см. ниже) для сборки.
- [x] **Канон — прогон 4d** (`features_v3.parquet`: 7542 попытки, X = 124; честный
      групповой split по `dataset_task_id`, 556 групп). Артефакты — `reports/4d/`,
      `models/4d/`, `PHASE4D_REPORT.md`. macro-F1 (LightGBM): `bundle` 0,918, `harness` 0,975,
      `model_family` 0,734 (точно 0.9176 / 0.9754 / 0.7343; ≈0,92 / ≈0,97 / ≈0,73;
      LR: 0,865 / 0,946 / 0,603; см. `metrics.tex`, ветка HONEST).
- [x] (история) Расширенный baseline-прогон 4b (`src/agent_traces/baseline_full.py`, LightGBM,
      сплит по `chain_attempt_id`): accuracy, macro-precision/recall/F1, weighted-F1,
      macro ROC-AUC (OvR), per-class precision/recall/F1, top-2.
      Артефакты — `reports/baseline_full/` (`metrics.json`, `per_class*.csv`, `confusion_*.csv`).
      Confusion-матрицы и macro-F1 совпадают с 4b; канон — 4d (см. предыдущий пункт).

## В работе (по исследованию, не по документам)

- [x] Пересборка датасета на актуальной выгрузке (мысли v2, расширенная телеметрия,
      восстановление 4 колонок действий) — **закрыто**: `data/processed/features_v3.parquet`
      (7542 попытки, X = 124); канон — прогон **4d**.
- [x] Повторное обучение после пересборки (`train.py --target all`) — **закрыто** прогоном
      **4d** (LR + LightGBM, CV; честный групповой split по `dataset_task_id`).
- [~] Замена demo-цифр на реальные (правится только `metrics.tex`): в HONEST уже стоят
      значения прогона 4d; DEMO-ветка сохранена как демонстрационная.

## Закрыто прогоном `baseline_full` (2026-12-10)

> **Историческая запись (прогон 4b).** Актуален канон 4d (см. выше).

- [x] Общая accuracy, macro-precision, macro-recall, weighted-F1, macro ROC-AUC (OvR),
      per-class precision/recall/F1, top-2 — для `bundle`/`harness`/`model_family` (LightGBM).
- [x] Confusion-матрицы для `bundle`/`harness`/`model_family` совпадают с 4b (max diff = 0).

Остаётся `\MetricTBD` в HONEST: качественные примеры ошибок (`\QualExOne`, `\QualExTwo`) и
общая оговорка на титуле (машинно не считаются), а также accuracy, macro-precision/recall и
macro ROC-AUC (OvR) — в артефактах прогона 4d не сохранены.

## Не начато

- [x] Честное групповое разбиение по `dataset_task_id` — **сделано** прогоном 4d (556 групп).
- [ ] Единая финальная модель на всех данных (сейчас только кросс-валидация / OOF-оценка).
- [x] Фаза 4c: интерпретация важностей признаков, проверка средо-специфичных артефактов — **закрыта** (см. `PHASE4C_REPORT.md`).
- [ ] Группа признаков T (текст) и объединение групп через стеккинг (late fusion).
- [ ] CPA-разметка в масштабе и оценка её вклада.

## Окружение сборки (важно)

В этом окружении нет TeX Live и нет доступа к GitHub-релизам/CTAN-индексу (скачивания
с крупных CDN блокируются). Порядок восстановления сборки:

1. Установлен портативный TeX Live 2026 из зеркала, доступного из окружения:
   `http://mirror.truenetwork.ru/CTAN/systems/texlive/tlnet` (профиль — `scheme-small`,
   `TEXDIR=/home/lina/texlive`).
2. Добавлены пакеты: `extsizes titlesec tocloft doublestroke algorithm2e multirow
   cyrillic cm-super babel-russian beamer pgf ifoddpage xspace relsize appendixnumberbeamer`.
3. **Движок — XeLaTeX.** Причина: пакет `pdflatex`-путь для русских шрифтов (T2A) в этой
   схеме неполон (нет LH-метрик размера 14.4pt), а XeLaTeX + `fontspec` + системный шрифт
   **Liberation Serif/Sans/Mono** (метрически совместимы с Times) даёт корректную кириллицу.
   В этом окружении TeX Gyre Termes оказался собран **без кириллицы**, поэтому в `report.tex`
   шрифты переведены на Liberation (прогон 8). В преамбулах используется
   `\usepackage{fontspec}` вместо `inputenc`/`fontenc`.

Команды:
```bash
export PATH=/home/lina/texlive/bin/x86_64-linux:$PATH
cd DOCS_Project && make          # собрать все 4 PDF
```

> Примечание: на машине с полным TeX Live и шрифтами CMU тот же исходник, вероятно,
> соберётся и `pdflatex`-ом после возврата `inputenc`/`fontenc`/`lmodern` в преамбулу;
> логика сборки при этом не меняется.

## Известные расхождения/ограничения среды

- MCP-доступ к PostgreSQL в этом окружении не работает, поэтому факты о данных взяты
  из текстовых артефактов проекта (не из live-запросов).
- `slides_honest.pdf`/`slides_demo.pdf` различаются содержимым (демо-слайды с метриками
  против слайда <<Статус и следующие шаги>>), но совпадают числом кадров (10).

## Окружение для `baseline_full` (важно)

- Проектный `.venv` в этом окружении **непригоден** для импорта pandas: `import pandas`
  падает с SIGSEGV (сегфолт), корень — `pyarrow`/`pandas 3.x` в этой сборке. Поэтому
  прогон выполнен в отдельном `uv`-окружении с пинами `numpy<2.3`, `pandas<3`,
  `scikit-learn`, `duckdb`, `lightgbm` и **без `pyarrow`** (чтение `features.parquet`
  идёт через `duckdb`-фолбэк `train.load_features`).
- Команда запуска:
  ```bash
  python src/agent_traces/baseline_full.py
  ```
- Скрипт переиспользует функции `train.py` (`make_splits`, `fit_fold`) и потому имеет
  идентичный 4b split и гиперпараметры LightGBM; сверка с 4b встроена в артефакты
  (`reproduction_check_vs_4b` в `metrics.json`).
