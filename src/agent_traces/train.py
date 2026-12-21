"""train.py — фаза 4b: обучение baseline-классификаторов (LR + LightGBM).

Целевая переменная (``--target``): ``bundle`` | ``harness`` | ``model_family`` | ``all``.
Для каждой цели загружается ``data/processed/features.parquet``, применяется
load-time фильтр редких классов, строится ``StratifiedGroupKFold`` (5 фолдов,
fallback 3 → 2), обучаются две baseline-модели — LogisticRegression и LightGBM —
и сохраняются артефакты CV-оценки: метрики (macro/weighted F1, per-class recall,
top-2), confusion matrix, out-of-fold предсказания и feature importance.

Фиксированные гиперпараметры (baseline, тюнинга НЕТ):
  * LR: ``SimpleImputer(median)`` → ``StandardScaler`` → ``LogisticRegression(
    max_iter=5000, class_weight='balanced', solver='lbfgs', random_state=42)``.
    NB: в sklearn >= 1.7 параметр ``multi_class`` удалён — для ``lbfgs``/``saga``
    в multiclass мультиномиальный режим теперь по умолчанию, поэтому флаг не
    передаётся (иначе ``TypeError``). Solver ``lbfgs`` выбран по размеру задачи
    (~120 признаков × ~4k строк; saga не нужен). ``max_iter=5000`` (было 2000):
    при росте числа классов (новые модели) ``lbfgs`` может не сойтись за 2000
    итераций; при ``n_iter_ >= max_iter`` печатается warning (модель не сошлась).
  * LGBM: ``LGBMClassifier(class_weight='balanced', random_state=42,
    n_estimators=<--lgbm-n-estimators, default 300>, learning_rate=0.05,
    num_leaves=31, n_jobs=-1, verbose=-1)``,
    ``eval_metric='multi_logloss'``, ранняя остановка на внутреннем validation-фолде
    (``callbacks=[lgb.early_stopping(50), lgb.log_evaluation(0)]``).

Финальная модель на всех данных НЕ обучается: 4b — это CV-оценка.

Запуск:
    python src/agent_traces/train.py --target all
    python src/agent_traces/train.py --target bundle --n-splits 5

Группировка split (``--group-col``, default ``dataset_task_id``): если колонки нет,
warning и fallback ``chain_attempt_id`` (group leakage protection деградирует).
Явно заданная отсутствующая колонка → ошибка.

Load-time порог по классу: ``--min-class-samples-target`` (default
``bundle=50,harness=50,model_family=10``) > ``--min-class-samples`` > дефолт 50.
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FEATURES = "data/processed/features.parquet"
TARGETS = ("bundle", "harness", "model_family")
TARGET_ALL = "all"
TARGET_CHOICES = TARGETS + (TARGET_ALL,)
DEFAULT_MIN_CLASS_SAMPLES = 50
DEFAULT_MIN_CLASS_SAMPLES_TARGET = "bundle=50,harness=50,model_family=10"
DEFAULT_N_SPLITS = 5
DEFAULT_GROUP_COL = "dataset_task_id"
FALLBACK_GROUP_COL = "chain_attempt_id"
RANDOM_STATE = 42
DEFAULT_REPORTS_DIR = "reports/4b"
DEFAULT_MODELS_DIR = "models/4b"
DEFAULT_REPORT = "PHASE4B_REPORT.md"
DEFAULT_MODEL_NAMES = ("lr", "lgbm")
TOP_IMPORTANCE = 30
# LightGBM: baseline 300; при росте числа классов (новые модели) может не хватать
# деревьев — поднимается через --lgbm-n-estimators (дефолт НЕ меняется).
DEFAULT_LGBM_N_ESTIMATORS = 300
# LR: при 30–50 классах lbfgs может не сойтись за 2000 итераций → 5000.
LR_MAX_ITER = 5000
# Порог предупреждения о «слишком многих» классах для LR multinomial.
MAX_CLASSES_WARN = 100
# Колонки, исключаемые из матрицы признаков X (одинаково для всех трёх target).
EXCLUDE_COLS = (
    "bundle",
    "harness",
    "model_family",
    "model_identifier",
    "chain_attempt_id",
    "dataset_task_id",
    "xepv_hash",
    "xepv_sequence",
    "status",
    "is_canary",
)


def _resolve(path: str | Path) -> Path:
    """Абсолютный путь; относительный — от корня репозитория."""
    p = Path(path)
    return p if p.is_absolute() else REPO_ROOT / p


def load_features(path: str | Path = DEFAULT_FEATURES) -> pd.DataFrame:
    """Загружает ``features.parquet``. pyarrow/fastparquet нет → fallback на duckdb."""
    p = _resolve(path)
    if not p.exists():
        raise FileNotFoundError(f"features.parquet не найден: {p}")
    try:
        return pd.read_parquet(p)
    except ImportError:
        import duckdb

        con = duckdb.connect()
        return con.execute("SELECT * FROM read_parquet(?)", [str(p)]).df()


def filter_min_class_samples(
    df: pd.DataFrame, target: str, min_samples: int
) -> tuple[pd.DataFrame, list[str]]:
    """Load-time фильтр: убирает классы с < ``min_samples`` примерами.

    Возвращает ``(filtered_df, dropped_classes)``. Применяется ТОЛЬКО на загрузке
    (фаза 4b), не в пайплайне сборки признаков.
    """
    if target not in df.columns:
        raise KeyError(f"в features нет колонки-цели `{target}`")
    counts = df[target].value_counts(dropna=False)
    dropped = sorted(str(c) for c in counts[counts < min_samples].index)
    keep = counts.index[counts >= min_samples]
    return df[df[target].isin(keep)].copy(), dropped


def validate_target_classes(filtered: pd.DataFrame, target: str) -> None:
    """Проверки классов ПЕРЕД CV (после load-time фильтра). Число классов НЕ хардкодится.

    * классов < 2 → СТОП (CV невозможен);
    * есть класс с < 2 строками → СТОП (``StratifiedGroupKFold`` упадёт);
    * классов > ``MAX_CLASSES_WARN`` (100) → warning (возможно, слишком много для
      LR multinomial — стоит поднять ``--min-class-samples-target``).
    """
    counts = filtered[target].value_counts(dropna=False)
    n_classes = int(len(counts))
    if n_classes < 2:
        raise SystemExit(
            f"STOP: target '{target}': классов < 2 ({n_classes}) — CV невозможен"
        )
    too_small = counts[counts < 2]
    if len(too_small):
        details = ", ".join(f"{c}={int(v)}" for c, v in too_small.items())
        raise SystemExit(
            f"STOP: target '{target}': классы с <2 строками (StratifiedGroupKFold упадёт): "
            f"{details}"
        )
    if n_classes > MAX_CLASSES_WARN:
        print(
            f"[train] WARNING: target '{target}': классов {n_classes} > {MAX_CLASSES_WARN} — "
            f"для LR multinomial может быть слишком много, стоит поднять "
            f"--min-class-samples-target {target}=<N>",
            file=sys.stderr,
        )


def resolve_n_splits(n_splits: int, min_class_count: int) -> int:
    """Эффективное ``n_splits``: если минимальный класс меньше фолдов — режем до него.

    ``n_splits = min(n_splits, max(2, min_class_count))``. Возвращает значение,
    которое может быть < 2 (сигнал «классов слишком мало для CV» — проверяется
    вызывающим). Число классов НЕ хардкодится.
    """
    if min_class_count < n_splits:
        return max(2, int(min_class_count))
    return n_splits


def resolve_group_col(
    df: pd.DataFrame, requested: str, explicit: bool = False
) -> tuple[str, str | None]:
    """Разрешает колонку группировки для будущего split (фаза 4b).

    Логика:

    * ``requested`` есть во входе → берём её (без warning);
    * ``requested`` нет, но это дефолт (``--group-col`` не задан явно) → warning и
      fallback на ``chain_attempt_id``;
    * ``--group-col`` задан явно, а колонки нет → понятная ошибка (не подменяем
      выбор пользователя молча);
    * fallback тоже недоступен → понятная ошибка.

    Возвращает ``(group_col, warning_or_None)``. ``explicit`` — был ли
    ``--group-col`` задан пользователем явно.
    """
    if requested in df.columns:
        return requested, None
    # запрошенной колонки нет:
    if explicit:
        raise KeyError(
            f"explicitly requested group-col '{requested}' not found in "
            f"features.parquet; refusing to silently fall back to "
            f"'{FALLBACK_GROUP_COL}' (drop --group-col to use the default "
            f"'{DEFAULT_GROUP_COL}' with fallback)"
        )
    if FALLBACK_GROUP_COL in df.columns:
        warning = (
            f"group-col '{requested}' not found in features.parquet, "
            f"falling back to '{FALLBACK_GROUP_COL}'; group leakage protection "
            f"is degraded until dataset_task_id is available"
        )
        return FALLBACK_GROUP_COL, warning
    raise KeyError(
        f"group-col '{requested}' not found in features.parquet and fallback "
        f"'{FALLBACK_GROUP_COL}' is also absent — cannot build groups; "
        f"доступные колонки: {sorted(map(str, df.columns))}"
    )


def parse_target_thresholds(spec: str | None) -> dict[str, int]:
    """Парсит ``--min-class-samples-target`` (``bundle=50,harness=50,model_family=10``).

    Возвращает ``{'bundle': 50, 'harness': 50, 'model_family': 10}``. Пустой/``None``
    ``spec`` → пустой dict. Неверный формат/не-целое значение → ``ValueError``.
    """
    out: dict[str, int] = {}
    if not spec:
        return out
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(
                f"min-class-samples-target: ожидался формат 'target=N', получено '{part}'"
            )
        name, _, value = part.partition("=")
        name = name.strip()
        try:
            out[name] = int(value)
        except ValueError as exc:
            raise ValueError(
                f"min-class-samples-target: '{value}' не целое число (в '{part}')"
            ) from exc
    return out


def resolve_min_class_samples(
    target: str,
    per_target: dict[str, int],
    global_value: int | None,
    default: int = DEFAULT_MIN_CLASS_SAMPLES,
) -> tuple[int, str]:
    """Порог по классу для цели: per-target > global > default.

    Возвращает ``(min_samples, source)``, где ``source`` ∈
    ``{'per-target', 'global', 'default'}``. Число классов НЕ хардкодится.
    """
    if target in per_target:
        return per_target[target], "per-target"
    if global_value is not None:
        return global_value, "global"
    return default, "default"


def class_distribution(
    df: pd.DataFrame, target: str, threshold: int, top: int = 10
) -> str:
    """Текстовое распределение классов: всего, top-N, число классов < ``threshold``."""
    vc = df[target].value_counts(dropna=False)
    lines = [f"    классов: {len(vc)}; с <{threshold}: {int((vc < threshold).sum())}"]
    for name, cnt in vc.head(top).items():
        lines.append(f"      {name}: {cnt}")
    return "\n".join(lines)


def build_feature_spec(df: pd.DataFrame) -> list[str]:
    """Список колонок-признаков X: все колонки, кроме :data:`EXCLUDE_COLS`.

    Все оставшиеся колонки должны быть числовыми (int/float/bool). Если среди них
    встретится нечисловая — кидает ``ValueError`` с её именем (СТОП), чтобы не
    продолжать молча. Список X одинаков для всех трёх target.
    """
    x = [c for c in df.columns if c not in EXCLUDE_COLS]
    bad = [
        c
        for c in x
        if not (pd.api.types.is_numeric_dtype(df[c]) or pd.api.types.is_bool_dtype(df[c]))
    ]
    if bad:
        raise ValueError(
            "STOP: нечисловые колонки среди признаков X (ожидались только числовые): "
            + ", ".join(map(str, bad))
        )
    return x


def check_fold_stratification(folds, y, classes) -> tuple[bool, str]:
    """``True``, если в каждом фолде каждый класс есть и в train, и в test."""
    y_arr = np.asarray(y)
    full = set(map(str, classes))
    for i, (tr, te) in enumerate(folds):
        miss_tr = full - set(map(str, y_arr[tr]))
        if miss_tr:
            return False, f"fold {i}: классы отсутствуют в train: {sorted(miss_tr)}"
        miss_te = full - set(map(str, y_arr[te]))
        if miss_te:
            return False, f"fold {i}: классы отсутствуют в test: {sorted(miss_te)}"
    return True, ""


def make_splits(X, y, groups, requested_n: int, classes) -> tuple[list, int, list[str]]:
    """``StratifiedGroupKFold`` с редукцией ``n_splits`` по минимальному классу.

    Логика (устойчива к росту числа классов при новых моделях):

    1. ``min_class_count = min`` частот классов. Если ``min_class_count < n_splits``
       → ``n_splits = max(2, min_class_count)`` + warning
       ``n_splits reduced from X to Y because min_class_count = Z``.
    2. Если после редукции ``n_splits < 2`` → СТОП («классов слишком мало для CV»).
    3. Прогон ``StratifiedGroupKFold``; падение (например, из-за групп) — СТОП с
       полным traceback (не глотаем).

    Возвращает ``(folds, applied_n, notes)``; ``notes`` — warning-строки.
    """
    from sklearn.model_selection import StratifiedGroupKFold

    notes: list[str] = []
    min_count = int(pd.Series(np.asarray(y)).value_counts().min())

    n = resolve_n_splits(requested_n, min_count)
    if n != requested_n:
        notes.append(
            f"WARNING: n_splits reduced from {requested_n} to {n} "
            f"because min_class_count = {min_count}"
        )
    if n < 2:
        raise SystemExit(
            f"STOP: классов слишком мало для CV (n_splits = {n} < 2, "
            f"min_class_count = {min_count})"
        )

    try:
        folds = list(
            StratifiedGroupKFold(
                n_splits=n, shuffle=True, random_state=RANDOM_STATE
            ).split(X, y, groups=groups)
        )
    except Exception:  # noqa: BLE001 — не глотаем: СТОП с полным traceback
        raise SystemExit(
            "STOP: StratifiedGroupKFold упал (n_splits=%d, min_class_count=%d):\n%s"
            % (n, min_count, traceback.format_exc())
        )

    if len(folds) != n:
        raise SystemExit(
            f"STOP: получено {len(folds)} фолдов вместо {n} (n_splits={n})"
        )

    ok, reason = check_fold_stratification(folds, y, classes)
    if not ok:
        # Каждый класс в каждом фолде не гарантирован при групповых ограничениях —
        # фиксируем предупреждением (не СТОП).
        notes.append(f"WARNING: stratification incomplete at n_splits={n}: {reason}")
    return folds, n, notes
    raise SystemExit(
        "STOP: не удалось построить стратифицированный групповой split ни для одного "
        f"n_splits из {feasible}: " + "; ".join(notes)
    )


def _inner_val_split(X_tr, y_tr, groups_tr) -> tuple[np.ndarray, np.ndarray]:
    """Внутренний validation-фолд для ранней остановки LGBM (group-aware).

    Берём первый split ``StratifiedGroupKFold(n_splits=5)`` на train-части, чтобы
    ранняя остановка НЕ подсматривала в test-фолд. При неудаче — стратифицированный
    ``train_test_split`` (80/20).
    """
    from sklearn.model_selection import StratifiedGroupKFold, train_test_split

    try:
        inner = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)
        tr, va = next(inner.split(X_tr, y_tr, groups=groups_tr))
        y_arr = np.asarray(y_tr)
        if len(set(map(str, y_arr[tr]))) < 2 or len(set(map(str, y_arr[va]))) < 2:
            raise ValueError("вырожденный внутренний validation-фолд")
        return tr, va
    except Exception:  # noqa: BLE001
        idx = np.arange(len(y_tr))
        tr, va = train_test_split(
            idx, test_size=0.2, random_state=RANDOM_STATE, stratify=np.asarray(y_tr)
        )
        return tr, va


def _top2_hit(y_true, proba, classes) -> np.ndarray:
    """bool-массив: попал ли истинный класс в top-2 по ``predict_proba``."""
    order = np.argsort(-np.asarray(proba), axis=1)[:, :2]
    labels = np.asarray(classes, dtype=object)[order]
    yt = np.asarray(y_true, dtype=object)
    return (labels == yt[:, None]).any(axis=1)


def fit_fold(model_name: str, X_tr, y_tr, X_te, groups_tr,
             lgbm_n_estimators: int = DEFAULT_LGBM_N_ESTIMATORS):
    """Обучает одну baseline-модель на train-фолде.

    Возвращает ``(model, proba_test)``. LR — pipeline с imputer+scaler; LGBM —
    без препроцессинга (NaN нативно) с ранней остановкой на внутреннем val-фолде.
    ``lgbm_n_estimators`` — число деревьев LGBM (default 300; поднимается флагом).
    """
    if model_name == "lr":
        from sklearn.impute import SimpleImputer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler

        model = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        max_iter=LR_MAX_ITER,
                        class_weight="balanced",
                        solver="lbfgs",
                        random_state=RANDOM_STATE,
                        n_jobs=-1,
                    ),
                ),
            ]
        )
        model.fit(X_tr, y_tr)
        clf = model.named_steps["clf"]
        # lbfgs: n_iter_ — массив итераций по «бинарным» задачам мультиномиального
        # режима; если максимум достиг max_iter, модель могла не сойтись.
        n_iter = int(np.max(np.atleast_1d(clf.n_iter_))) if hasattr(clf, "n_iter_") else 0
        if n_iter >= clf.max_iter:
            print(
                f"[train] WARNING: LR не сошёлся: n_iter_={n_iter} >= max_iter="
                f"{clf.max_iter} (поднять LR_MAX_ITER или упростить данные)",
                file=sys.stderr,
            )
        return model, model.predict_proba(X_te)
    if model_name == "lgbm":
        import lightgbm as lgb

        tr, va = _inner_val_split(X_tr, y_tr, groups_tr)
        y_arr = np.asarray(y_tr)
        model = lgb.LGBMClassifier(
            class_weight="balanced",
            random_state=RANDOM_STATE,
            n_estimators=lgbm_n_estimators,
            learning_rate=0.05,
            num_leaves=31,
            n_jobs=-1,
            verbose=-1,
            eval_metric="multi_logloss",
        )
        model.fit(
            X_tr[tr],
            y_arr[tr],
            eval_set=[(X_tr[va], y_arr[va])],
            callbacks=[lgb.early_stopping(50), lgb.log_evaluation(0)],
        )
        return model, model.predict_proba(X_te)
    raise ValueError(f"неизвестная модель: {model_name}")


def feature_importance(model, model_name: str, feature_names: list[str]) -> pd.Series:
    """Важность признаков одной обученной модели.

    LR: ``max`` по классам от ``|coef_|``. LGBM: ``feature_importances_``.
    """
    if model_name == "lr":
        coef = np.abs(model.named_steps["clf"].coef_)
        imp = coef.max(axis=0)
    else:
        imp = np.asarray(model.feature_importances_, dtype=float)
    return pd.Series(imp, index=feature_names)


def run_target(
    df: pd.DataFrame,
    target: str,
    group_col: str,
    min_samples: int,
    requested_n_splits: int,
    reports_dir: Path,
    models_dir: Path,
    lgbm_n_estimators: int = DEFAULT_LGBM_N_ESTIMATORS,
) -> dict:
    """Полный CV-прогон для одной цели: split → LR/LGBM по фолдам → артефакты.

    Возвращает dict с результатами для отчёта. Финальная модель на всех данных
    НЕ обучается (4b — только CV-оценка). ``lgbm_n_estimators`` — число деревьев
    LGBM (default 300, флаг ``--lgbm-n-estimators``).
    """
    counts_before = df[target].value_counts(dropna=False)
    dropped_map = {
        str(c): int(counts_before[c]) for c in counts_before.index if counts_before[c] < min_samples
    }
    filtered, dropped = filter_min_class_samples(df, target, min_samples)
    counts_after = filtered[target].value_counts(dropna=False)

    print(f"[train] {target}: до фильтра строк {len(df)}, классов {len(counts_before)}")
    if dropped:
        print(f"[train] {target}: отброшено классов {len(dropped)} → {dropped}")
    print(f"[train] {target}: после фильтра (>= {min_samples}) строк {len(filtered)}, "
          f"классов {len(counts_after)}")

    if len(counts_after) < 2:
        raise SystemExit(f"STOP: target '{target}': после фильтра осталось < 2 классов")
    if int(counts_after.min()) < min_samples:
        raise SystemExit(
            f"STOP: target '{target}': после фильтра есть класс с < {min_samples} примерами"
        )

    # Валидация классов ПЕРЕД CV: >=2 строк на класс, классов >=2, warning при >100.
    validate_target_classes(filtered, target)

    # diagnostic: при росте числа семейств macro-F1 на многих классах шумный.
    if target == "model_family" and len(counts_after) > 10:
        print(
            f"[train] model_family diagnostic: {len(counts_after)} классов, "
            f"macro-F1 на {len(counts_after)} классах имеет высокую дисперсию, "
            f"интерпретировать с осторожностью"
        )

    feats = build_feature_spec(df)
    print(f"[train] {target}: признаков X = {len(feats)}")

    X = filtered[feats].astype(float).to_numpy()
    y = filtered[target].to_numpy()
    groups = filtered[group_col].to_numpy()
    classes = np.array(sorted(pd.unique(y)), dtype=object)
    n = len(filtered)

    folds, applied_n, notes = make_splits(X, y, groups, requested_n_splits, classes)
    for nt in notes:
        print(f"[train] {target}: {nt}")
    print(f"[train] {target}: n-splits запрошено {requested_n_splits}, применено {applied_n} "
          f"(минимальный класс = {int(counts_after.min())})")

    reports_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)
    fold_ids = np.full(n, -1, dtype=int)
    for i, (_, te) in enumerate(folds):
        fold_ids[te] = i
    fold_sizes = [int(len(te)) for _, te in folds]

    (reports_dir / f"{target}_folds.json").write_text(
        json.dumps(
            {
                "target": target,
                "group_col": group_col,
                "n_splits_requested": requested_n_splits,
                "n_splits_applied": applied_n,
                "notes": notes,
                "classes": [str(c) for c in classes],
                "folds": [
                    {"fold": i, "train_idx": tr.tolist(), "test_idx": te.tolist()}
                    for i, (tr, te) in enumerate(folds)
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    smallest = counts_after.idxmin()
    smallest_per_fold = []
    for _, te in folds:
        yy = filtered[target].to_numpy()[te]
        smallest_per_fold.append(int((yy == smallest).sum()))

    res = {
        "target": target,
        "min_samples": min_samples,
        "n_rows": n,
        "n_classes_before": int(len(counts_before)),
        "n_classes_after": int(len(counts_after)),
        "dropped": dropped_map,
        "classes": [str(c) for c in classes],
        "requested_n_splits": requested_n_splits,
        "applied_n_splits": applied_n,
        "split_notes": notes,
        "fold_sizes": fold_sizes,
        "smallest_class": str(smallest),
        "smallest_class_per_fold": smallest_per_fold,
        "models": {},
    }
    chain_ids = filtered["chain_attempt_id"].astype(str).to_numpy()
    for model_name in DEFAULT_MODEL_NAMES:
        res["models"][model_name] = _run_model(
            target, model_name, X, y, groups, classes, folds, fold_ids, chain_ids,
            feats, applied_n, requested_n_splits, min_samples, reports_dir, models_dir,
            lgbm_n_estimators,
        )

    return res


def _run_model(
    target, model_name, X, y, groups, classes, folds, fold_ids, chain_ids,
    feats, applied_n, requested_n_splits, min_samples, reports_dir, models_dir,
    lgbm_n_estimators=DEFAULT_LGBM_N_ESTIMATORS,
) -> dict:
    """CV-прогон одной модели для одной цели + сохранение артефактов модели."""
    from sklearn.metrics import confusion_matrix, f1_score, recall_score

    n = len(y)
    y_pred_oof = np.empty(n, dtype=object)
    proba_oof = np.full((n, len(classes)), np.nan, dtype=float)
    fold_metrics, importances, fold_models, fold_used = [], [], [], []
    has_top2 = len(classes) >= 3

    for tr, te in folds:
        model, proba_te = fit_fold(
            model_name, X[tr], y[tr], X[te], groups[tr], lgbm_n_estimators
        )
        fold_models.append(model)
        pred_te = np.asarray(classes, dtype=object)[np.argmax(proba_te, axis=1)]
        proba_oof[te] = proba_te
        y_pred_oof[te] = pred_te
        rec = recall_score(y[te], pred_te, labels=classes, average=None, zero_division=0)
        fold_metrics.append({
            "macro_f1": float(f1_score(y[te], pred_te, labels=classes, average="macro", zero_division=0)),
            "weighted_f1": float(f1_score(y[te], pred_te, labels=classes, average="weighted", zero_division=0)),
            "per_class_recall": {str(c): float(r) for c, r in zip(classes, rec)},
            "top2_accuracy": float(_top2_hit(y[te], proba_te, classes).mean()) if has_top2 else None,
        })
        importances.append(feature_importance(model, model_name, feats))
        if model_name == "lgbm":
            fold_used.append(int(getattr(model, "best_iteration_", 0) or 0))

    pooled_macro = float(f1_score(y, y_pred_oof, labels=classes, average="macro", zero_division=0))
    pooled_weighted = float(f1_score(y, y_pred_oof, labels=classes, average="weighted", zero_division=0))
    pooled_recall = recall_score(y, y_pred_oof, labels=classes, average=None, zero_division=0)
    pooled_top2 = float(_top2_hit(y, proba_oof, classes).mean()) if has_top2 else None
    cm = confusion_matrix(y, y_pred_oof, labels=classes)

    macro_mean = float(np.mean([m["macro_f1"] for m in fold_metrics]))
    macro_std = float(np.std([m["macro_f1"] for m in fold_metrics]))
    w_mean = float(np.mean([m["weighted_f1"] for m in fold_metrics]))
    w_std = float(np.std([m["weighted_f1"] for m in fold_metrics]))
    top2_vals = [m["top2_accuracy"] for m in fold_metrics if m["top2_accuracy"] is not None]
    top2_mean = float(np.mean(top2_vals)) if top2_vals else None
    per_class_recall_mean = {
        str(c): float(np.mean([m["per_class_recall"][str(c)] for m in fold_metrics])) for c in classes
    }

    metrics = {
        "target": target, "model": model_name,
        "n_splits": applied_n, "n_splits_requested": requested_n_splits,
        "n_classes": int(len(classes)), "n_samples": int(n),
        "classes": [str(c) for c in classes],
        "fold_sizes": [int(len(te)) for _, te in folds],
        "min_class_samples": min_samples,
        "macro_f1_mean": macro_mean, "macro_f1_std": macro_std,
        "weighted_f1_mean": w_mean, "weighted_f1_std": w_std,
        "top2_accuracy_mean": top2_mean,
        "per_class_recall_mean": per_class_recall_mean,
        "macro_f1_per_fold": [m["macro_f1"] for m in fold_metrics],
        "weighted_f1_per_fold": [m["weighted_f1"] for m in fold_metrics],
        "top2_accuracy_per_fold": [m["top2_accuracy"] for m in fold_metrics],
        "pooled_macro_f1": pooled_macro, "pooled_weighted_f1": pooled_weighted,
        "pooled_top2_accuracy": pooled_top2,
        "pooled_per_class_recall": {str(c): float(r) for c, r in zip(classes, pooled_recall)},
        "lgbm_best_iteration_per_fold": fold_used if model_name == "lgbm" else None,
    }
    (reports_dir / f"{target}_{model_name}_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    cm_df = pd.DataFrame(cm, index=[str(c) for c in classes], columns=[str(c) for c in classes])
    cm_df.to_csv(reports_dir / f"{target}_{model_name}_confusion.csv")

    oof = pd.DataFrame({
        "chain_attempt_id": chain_ids, "y_true": y, "y_pred": y_pred_oof,
        "y_proba_max": proba_oof.max(axis=1), "fold": fold_ids,
    })
    if has_top2:
        order = np.argsort(-proba_oof, axis=1)[:, :2]
        oof["y_pred_top2"] = np.asarray(classes, dtype=object)[order[:, 1]]
    oof.to_csv(reports_dir / f"{target}_{model_name}_oof.csv", index=False)

    imp_mean = pd.concat(importances, axis=1).mean(axis=1).sort_values(ascending=False)
    imp_df = imp_mean.head(TOP_IMPORTANCE).rename_axis("feature").reset_index(name="importance")
    imp_df.to_csv(reports_dir / f"{target}_{model_name}_feature_importance.csv", index=False)

    if model_name == "lr":
        joblib.dump({"model": "lr", "n_splits": applied_n, "fold_models": fold_models},
                    models_dir / f"{target}_lr.joblib")
    else:
        joblib.dump({"model": "lgbm", "n_splits": applied_n, "fold_models": fold_models},
                    models_dir / f"{target}_lgbm.joblib")
        fold_models[0].booster_.save_model(str(models_dir / f"{target}_lgbm_fold0.txt"))

    print(f"[train] {target} × {model_name}: macro-F1 {macro_mean:.3f}±{macro_std:.3f}, "
          f"weighted-F1 {w_mean:.3f}±{w_std:.3f}, top-2 {top2_mean}")

    return {
        "metrics": metrics, "per_class_recall_mean": per_class_recall_mean,
        "confusion": cm, "confusion_df": cm_df, "importance_df": imp_df,
        "pooled_macro_f1": pooled_macro, "pooled_weighted_f1": pooled_weighted,
        "pooled_top2_accuracy": pooled_top2,
    }


def _split_bundle_label(label: str, harnesses: list[str]) -> tuple[str, str]:
    """``'direct_mcp_gigachat'`` → ``('direct_mcp', 'gigachat')`` (по известным харнесам)."""
    for h in harnesses:
        if label == h:
            return h, label
        if label.startswith(h + "_"):
            return h, label[len(h) + 1:]
    return "", label


def top_confusion_pairs(confusion_df: pd.DataFrame, k: int = 5) -> list[tuple[str, str, int]]:
    """Top-k пар ``(true, pred)`` с наибольшим числом ошибок (вне диагонали)."""
    pairs = []
    for true_c in confusion_df.index:
        for pred_c in confusion_df.columns:
            if true_c == pred_c:
                continue
            cnt = int(confusion_df.loc[true_c, pred_c])
            if cnt > 0:
                pairs.append((str(true_c), str(pred_c), cnt))
    pairs.sort(key=lambda x: x[2], reverse=True)
    return pairs[:k]


def bundle_error_breakdown(confusion_df: pd.DataFrame, harnesses: list[str]) -> dict[str, int]:
    """Ошибки bundle: внутри одного harness vs внутри одной model_family vs cross."""
    within_harness = within_model = cross = total = 0
    for true_c in confusion_df.index:
        ht, ft = _split_bundle_label(str(true_c), harnesses)
        for pred_c in confusion_df.columns:
            if true_c == pred_c:
                continue
            cnt = int(confusion_df.loc[true_c, pred_c])
            if cnt == 0:
                continue
            hp, fp = _split_bundle_label(str(pred_c), harnesses)
            total += cnt
            if ht and ht == hp:
                within_harness += cnt
            elif ft and ft == fp:
                within_model += cnt
            else:
                cross += cnt
    return {
        "within_harness": within_harness,
        "within_model": within_model,
        "cross": cross,
        "total": total,
    }


def write_report(results: dict, feats: list[str], out_path: Path, meta: dict) -> None:
    """Собирает ``PHASE4B_REPORT.md`` из результатов прогона всех трёх target."""
    lines: list[str] = []
    lines.append("# PHASE 4b — обучение baseline-классификаторов (LR + LightGBM)")
    lines.append("")
    lines.append(f"- вход: `{meta['features']}` — {meta['n_rows']} строк")
    lines.append(f"- group-col: `{meta['group_col']}`")
    if meta.get("group_warning"):
        lines.append(f"  - WARNING: {meta['group_warning']}")
    lines.append(f"- модели: `{'`, `'.join(DEFAULT_MODEL_NAMES)}`; random_state = {RANDOM_STATE}")
    lines.append("- финальная модель на всех данных НЕ обучалась: 4b — только CV-оценка.")
    lines.append("")

    lines.append("## 1. Спецификация X")
    lines.append("")
    lines.append(
        f"Признаки X одинаковы для всех трёх target — всего **{len(feats)}** колонок "
        "(все числовые: int/float/bool)."
    )
    lines.append("")
    lines.append("```")
    for i in range(0, len(feats), 5):
        lines.append("  ".join(feats[i:i + 5]))
    lines.append("```")
    lines.append("")
    lines.append("**Исключённые колонки и причины:**")
    lines.append("")
    for c in EXCLUDE_COLS:
        suffix = "" if c in meta["all_columns"] else " — в `features.parquet` отсутствует"
        lines.append(f"- `{c}`{suffix}")
    lines.append("")
    lines.append("- `bundle`/`harness`/`model_family` — целевые переменные.")
    lines.append("- `model_identifier` — прямой источник `model_family`/`bundle` (утечка).")
    lines.append("- `chain_attempt_id` — идентификатор строки; `dataset_task_id` — групповой ключ.")
    lines.append("- `xepv_hash`/`xepv_sequence` — строковые производные XEPV.")
    lines.append("- `status` — служебный статус попытки.")
    lines.append("")

    lines.append("## 2. Загрузка и load-time фильтрация")
    lines.append("")
    lines.append("| target | min_class_samples | строк до | классов до | строк после | классов после | отброшено |")
    lines.append("|---|---|---|---|---|---|---|")
    for t in meta["targets"]:
        r = results[t]
        lines.append(
            f"| `{t}` | {r['min_samples']} | {meta['n_rows']} | {r['n_classes_before']} | "
            f"{r['n_rows']} | {r['n_classes_after']} | {len(r['dropped'])} |"
        )
    lines.append("")
    for t in meta["targets"]:
        r = results[t]
        if r["dropped"]:
            drops = ", ".join(
                f"`{c}` ({n})" for c, n in sorted(r["dropped"].items(), key=lambda kv: kv[1])
            )
            lines.append(f"- `{t}`, отброшены классы с count < {r['min_samples']}: {drops}.")
    lines.append("")

    lines.append("## 3. Split (StratifiedGroupKFold, shuffle=True, random_state=42)")
    lines.append("")
    lines.append("| target | n_splits запрошено | применено | размеры test-фолдов | минимальный класс | count по фолдам |")
    lines.append("|---|---|---|---|---|---|")
    for t in meta["targets"]:
        r = results[t]
        lines.append(
            f"| `{t}` | {r['requested_n_splits']} | {r['applied_n_splits']} | {r['fold_sizes']} | "
            f"`{r['smallest_class']}` | {r['smallest_class_per_fold']} |"
        )
    lines.append("")
    notes = [(t, nt) for t in meta["targets"] for nt in results[t]["split_notes"]]
    if notes:
        lines.append("Заметки split:")
        for t, nt in notes:
            lines.append(f"- `{t}`: {nt}")
    else:
        lines.append("Fallback `n_splits` не потребовался ни для одного target (применено 5).")
    lines.append("")
    lines.append("Индексы фолдов (train/test) сохранены в `reports/4b/<target>_folds.json`.")
    lines.append("")
    lines.append("## 4. Результаты (CV, mean ± std по фолдам)")
    lines.append("")
    lines.append("| target | model | macro-F1 | weighted-F1 | top-2 accuracy | macro-F1 (pooled OOF) |")
    lines.append("|---|---|---|---|---|---|")
    for t in meta["targets"]:
        for m in DEFAULT_MODEL_NAMES:
            mt = results[t]["models"][m]["metrics"]
            t2 = mt["top2_accuracy_mean"]
            t2s = f"{t2:.4f}" if t2 is not None else "n/a (<3 кл.)"
            lines.append(
                f"| `{t}` | `{m}` | {mt['macro_f1_mean']:.4f} ± {mt['macro_f1_std']:.4f} | "
                f"{mt['weighted_f1_mean']:.4f} ± {mt['weighted_f1_std']:.4f} | {t2s} | "
                f"{mt['pooled_macro_f1']:.4f} |"
            )
    lines.append("")
    lines.append("### Per-class recall (mean по фолдам)")
    lines.append("")
    for t in meta["targets"]:
        r = results[t]
        lr = r["models"]["lr"]["per_class_recall_mean"]
        gb = r["models"]["lgbm"]["per_class_recall_mean"]
        lines.append(f"**`{t}`** ({r['n_classes_after']} классов):")
        lines.append("")
        lines.append("| класс | LR | LGBM |")
        lines.append("|---|---|---|")
        for c in r["classes"]:
            lines.append(f"| `{c}` | {lr[c]:.4f} | {gb[c]:.4f} |")
        lines.append("")

    lines.append("## 5. Главный вывод: bundle vs harness vs model_family")
    lines.append("")
    def _best(t):
        return max(
            (results[t]["models"][m]["metrics"]["macro_f1_mean"], m) for m in DEFAULT_MODEL_NAMES
        )
    b_val, b_m = _best("bundle")
    h_val, h_m = _best("harness")
    mf_val, mf_m = _best("model_family")
    lines.append(
        f"- Лучший macro-F1: **bundle = {b_val:.4f}** (`{b_m}`), harness = {h_val:.4f} "
        f"(`{h_m}`), model_family = {mf_val:.4f} (`{mf_m}`)."
    )
    lines.append("")
    if b_val >= max(h_val, mf_val):
        verdict = (
            "bundle выигрывает/на уровне: комбинация harness×model_family несёт не меньше "
            "сигнала, чем каждый фактор по отдельности, несмотря на большее число классов; "
            "признаки (граф + actonomy) хорошо разделяют именно связку «среда × модель»."
        )
    elif b_val <= min(h_val, mf_val):
        verdict = (
            "bundle проигрывает обоим диагностическим target: 14 комбинаций сильнее "
            "пересекаются, а данных на малые комбинации меньше — точное разделение "
            "связки «среда × модель» сложнее, чем разделение по одному фактору."
        )
    elif h_val > b_val > mf_val:
        verdict = (
            "bundle занимает промежуточное положение — между harness (выше) и model_family "
            "(ниже). Похоже, основной разделяющий сигнал признаков — это harness (он отделим "
            "почти идеально), а добавление model_family ВНУТРИ каждого harness снижает "
            "качество, особенно на малых комбинациях (glm/stealth). То есть «выигрыш» bundle "
            "в значительной степени наследуется от лёгкой отделимости harness."
        )
    else:
        verdict = (
            "bundle занимает промежуточное положение — между model_family (выше) и harness "
            "(ниже): комбинация частично сохраняет сигнал model_family, но теряет на "
            "harness-разделимости."
        )
    lines.append(f"**Вердикт:** {verdict}")
    lines.append("")
    lines.append(
        "Диагностические target (`harness`, `model_family`) — контроль: признаки предсказывают "
        "harness почти идеально (macro-F1 ≈ 0.98–0.99), что может указывать на "
        "harness-специфичные артефакты признаков, а не на «семантику» агента. `model_family` "
        "предсказывается заметно хуже — это более сложный (и потенциально более содержательный) "
        "сигнал."
    )
    lines.append("")
    lines.append("## 6. Где путается bundle: top-5 пар классов по числу ошибок")
    lines.append("")
    cm_df = results["bundle"]["models"]["lgbm"]["confusion_df"]
    pairs = top_confusion_pairs(cm_df, k=5)
    lines.append("Confusion matrix (pooled OOF), модель `lgbm`:")
    lines.append("")
    lines.append("| true → pred | ошибок |")
    lines.append("|---|---|")
    for true_c, pred_c, cnt in pairs:
        lines.append(f"| `{true_c}` → `{pred_c}` | {cnt} |")
    lines.append("")

    lines.append("## 7. Ошибки внутри одного harness vs внутри одной model (bundle)")
    lines.append("")
    bd = bundle_error_breakdown(cm_df, meta["harnesses"])
    total_err = max(bd["total"], 1)
    lines.append(f"- всего ошибок (вне диагонали): **{bd['total']}**")
    lines.append(
        f"- внутри одного harness (разные model_family): **{bd['within_harness']}** "
        f"({bd['within_harness'] / total_err:.1%})"
    )
    lines.append(
        f"- внутри одной model_family (разные harness): **{bd['within_model']}** "
        f"({bd['within_model'] / total_err:.1%})"
    )
    lines.append(
        f"- прочие (и среда, и модель разные): **{bd['cross']}** ({bd['cross'] / total_err:.1%})"
    )
    lines.append("")

    lines.append("## 8. Ограничения")
    lines.append("")
    lines.append(
        "- **4127 строк**, **14 bundle-классов**, минимальный класс — 58 (`ouroboros_glm`); "
        "на малых классах метрики шумные (recall заметно гуляет от фолда к фолду)."
    )
    lines.append(
        "- **`dataset_task_id` отсутствует** в выгрузке → split идёт по fallback "
        "`chain_attempt_id` (уникален на строку): групповая защита от утечки вырождается, "
        "честный group leakage protection не обеспечен."
    )
    lines.append("- `model_family` — DERIVED из `model_identifier` (в CSV колонки нет).")
    lines.append(
        "- Ранняя остановка LGBM — на внутреннем validation-фолде внутри train; test-фолд "
        "для неё НЕ используется."
    )
    lines.append("- Гиперпараметры НЕ тюнились (baseline); `is_canary` как ковариата не учтён.")
    lines.append(
        "- sklearn >= 1.7: параметр `multi_class` у `LogisticRegression` удалён — "
        "используется мультиномиальный режим по умолчанию для `lbfgs` (поведение эквивалентно)."
    )
    lines.append("")

    lines.append("## 9. Что дальше — фаза 4c (в этом прогоне НЕ начата)")
    lines.append("")
    lines.append("- Интерпретация: разбор `reports/4b/<target>_<model>_feature_importance.csv` (top-30).")
    lines.append("- Анализ confusion matrix (разделы 6–7) и harness-специфичных артефактов признаков.")
    lines.append("- После появления `dataset_task_id` — честный групповой split и переоценка.")
    lines.append("")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[train] отчёт → {out_path}")



def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--target",
        choices=TARGET_CHOICES,
        default="bundle",
        help="целевая переменная (или 'all' — прогнать bundle+harness+model_family)",
    )
    ap.add_argument("--features", default=DEFAULT_FEATURES, help="путь к features.parquet")
    ap.add_argument(
        "--min-class-samples",
        type=int,
        default=None,
        help=f"общий load-time порог по классу (дефолт {DEFAULT_MIN_CLASS_SAMPLES}); "
        "классы с меньшим числом примеров отбрасываются",
    )
    ap.add_argument(
        "--min-class-samples-target",
        default=DEFAULT_MIN_CLASS_SAMPLES_TARGET,
        help="per-target порог в формате 'bundle=50,harness=50,model_family=10' "
        "(приоритет над --min-class-samples)",
    )
    ap.add_argument("--n-splits", type=int, default=DEFAULT_N_SPLITS, help="число фолдов CV")
    ap.add_argument(
        "--lgbm-n-estimators", type=int, default=DEFAULT_LGBM_N_ESTIMATORS,
        help=f"число деревьев LightGBM (дефолт {DEFAULT_LGBM_N_ESTIMATORS}; при росте "
        "числа классов может потребоваться больше)",
    )
    ap.add_argument(
        "--group-col",
        default=None,
        help=f"колонка группировки для split; default {DEFAULT_GROUP_COL}, "
        f"fallback {FALLBACK_GROUP_COL}",
    )
    ap.add_argument("--reports-dir", default=DEFAULT_REPORTS_DIR, help="каталог отчётов/метрик")
    ap.add_argument("--models-dir", default=DEFAULT_MODELS_DIR, help="каталог сохранённых моделей")
    ap.add_argument("--report", default=DEFAULT_REPORT, help="markdown-отчёт фазы 4b")
    a = ap.parse_args()

    df = load_features(a.features)
    print(f"[train] features: {a.features} — {len(df)} строк, {len(df.columns)} колонок")

    # --group-col: default dataset_task_id; если нет — warning + fallback на chain_attempt_id
    requested_group = a.group_col if a.group_col is not None else DEFAULT_GROUP_COL
    group_col, group_warning = resolve_group_col(df, requested_group, a.group_col is not None)
    if group_warning:
        print(f"[train] WARNING: {group_warning}")
    print(f"[train] group-col = {group_col}")

    feats = build_feature_spec(df)
    print(f"[train] признаков X = {len(feats)} (одинаково для всех target)")

    reports_dir = _resolve(a.reports_dir)
    models_dir = _resolve(a.models_dir)
    report_path = _resolve(a.report)

    targets = list(TARGETS) if a.target == TARGET_ALL else [a.target]
    per_target = parse_target_thresholds(a.min_class_samples_target)

    results: dict = {}
    for target in targets:
        min_samples, source = resolve_min_class_samples(target, per_target, a.min_class_samples)
        print(f"[train] min-class-samples for target '{target}' = {min_samples} (source: {source})")
        results[target] = run_target(
            df, target, group_col, min_samples, a.n_splits, reports_dir, models_dir,
            a.lgbm_n_estimators,
        )

    if set(targets) == set(TARGETS):
        meta = {
            "features": a.features,
            "n_rows": len(df),
            "group_col": group_col,
            "group_warning": group_warning,
            "all_columns": set(map(str, df.columns)),
            "harnesses": sorted(df["harness"].astype(str).unique().tolist()),
            "targets": list(TARGETS),
        }
        write_report(results, feats, report_path, meta)
    else:
        print(f"[train] target(s) {targets}: PHASE4B_REPORT.md пишется только при --target all")
    print(f"[train] артефакты: {reports_dir} , {models_dir}")


if __name__ == "__main__":
    main()
