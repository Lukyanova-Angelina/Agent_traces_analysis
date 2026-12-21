"""lgbm_tuning_5c.py — фаза 5c: тюнинг LightGBM (nested grouped CV).

Задача 5c: подобрать гиперпараметры LightGBM для трёх target и честно оценить
выигрыш относительно канона 4d (0.9176 / 0.9754 / 0.7343).

Протокол (СТОП-гейт на честность отбора — nesting):
  * **внешние** фолды НЕ строятся заново: берутся 1:1 из ``reports/4d/<target>_folds.json``
    (StratifiedGroupKFold(5, shuffle=True, rs=42), group-col ``dataset_task_id``) —
    поэтому 5c сравнимо с 4d «в лоб»;
  * **отбор** гиперпараметров для каждого внешнего фолда k делается по внутренним
    групповым фолдам (``StratifiedGroupKFold(3, shuffle=True, rs=42)``) на
    outer-train_k; test_k в отборе НЕ участвует;
  * после отбора конфиг фитится на outer-train_k и оценивается на test_k;
  * итоговая метрика 5c = mean macro-F1 по 5 внешним фолдам (unbiased nested estimate).

Процедура фита LGBM 1:1 с 4d (``train.fit_fold(..., 'lgbm')``): ранняя остановка
(50 раундов) на внутреннем group-aware validation-фолде внутри train
(``train._inner_val_split``), ``class_weight='balanced'``, ``random_state=42``.

``train.py`` НЕ правится — переиспользуются ``load_features``, ``build_feature_spec``,
``filter_min_class_samples``, ``_inner_val_split``.

Артефакты (новые; 4b/4c/4d/5a не перезаписываются): ``reports/5c/`` и ``models/5c/``.

Запуск:
    PYTHONPATH=$PWD/src python -m agent_traces.lgbm_tuning_5c --target all
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

try:  # обычный запуск: PYTHONPATH содержит <repo>/src
    from agent_traces import train as T
except ModuleNotFoundError:  # ``python src/agent_traces/lgbm_tuning_5c.py``
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent_traces import train as T

REPO_ROOT = T.REPO_ROOT
DEFAULT_FEATURES = "data/processed/features_v3.parquet"
REFERENCE_FOLDS = "reports/4d"
REFERENCE_METRICS = "reports/4d"
DEFAULT_REPORTS_DIR = "reports/5c"
DEFAULT_MODELS_DIR = "models/5c"
TARGETS = ("bundle", "harness", "model_family")
INNER_SPLITS = 3
RANDOM_STATE = 42
EARLY_STOPPING_ROUNDS = 50
# n_jobs=-1 на этой машине даёт переподписку потоков (6.4с/фит); 4 потока — 3.3с
# при идентичных best_iteration/logloss (замер: /tmp/bench_lgbm.py).
LGBM_N_JOBS = 4
MIN_CLASS_SAMPLES = {"bundle": 50, "harness": 50, "model_family": 10}

# 10 конфигов (бюджет 8–10 по решению заказчика). C0 = база 4d.
CONFIGS: list[tuple[str, dict]] = [
    ("C0_base4d", dict(num_leaves=31, learning_rate=0.05, n_estimators=300,
                       min_child_samples=20, class_weight="balanced")),
    ("C1_leaves15", dict(num_leaves=15, learning_rate=0.05, n_estimators=300,
                         min_child_samples=20, class_weight="balanced")),
    ("C2_leaves63", dict(num_leaves=63, learning_rate=0.05, n_estimators=300,
                         min_child_samples=20, class_weight="balanced")),
    ("C3_leaves127", dict(num_leaves=127, learning_rate=0.05, n_estimators=300,
                          min_child_samples=20, class_weight="balanced")),
    ("C4_lr_slow1000", dict(num_leaves=31, learning_rate=0.02, n_estimators=1000,
                            min_child_samples=20, class_weight="balanced")),
    ("C5_lr_fast", dict(num_leaves=31, learning_rate=0.10, n_estimators=300,
                        min_child_samples=20, class_weight="balanced")),
    ("C6_reg_ff_bf", dict(num_leaves=63, learning_rate=0.03, n_estimators=800,
                          min_child_samples=40, feature_fraction=0.8,
                          bagging_fraction=0.8, bagging_freq=1,
                          lambda_l1=1.0, lambda_l2=1.0, class_weight="balanced")),
    ("C7_subsample", dict(num_leaves=31, learning_rate=0.05, n_estimators=600,
                          min_child_samples=20, feature_fraction=0.6,
                          bagging_fraction=0.7, bagging_freq=1,
                          class_weight="balanced")),
    ("C8_mcs5", dict(num_leaves=63, learning_rate=0.05, n_estimators=600,
                     min_child_samples=5, class_weight="balanced")),
    ("C9_nocw_big", dict(num_leaves=127, learning_rate=0.03, n_estimators=1000,
                         min_child_samples=10, feature_fraction=0.8,
                         bagging_fraction=0.8, bagging_freq=1, class_weight=None)),
]


def _macro_f1(y_true, proba, classes) -> float:
    from sklearn.metrics import f1_score

    pred = np.asarray(classes, dtype=object)[np.argmax(np.asarray(proba), axis=1)]
    return float(f1_score(y_true, pred, average="macro", labels=list(classes)))


def _top2(y_true, proba, classes) -> float:
    return float(np.mean(T._top2_hit(y_true, proba, classes)))


def fit_lgbm(params: dict, X_tr, y_tr, groups_tr, X_pred):
    """LGBM с ранней остановкой на внутреннем group-aware фолде (процедура 1:1 с 4d)."""
    import lightgbm as lgb

    tr, va = T._inner_val_split(X_tr, y_tr, groups_tr)
    model = lgb.LGBMClassifier(
        random_state=RANDOM_STATE,
        n_jobs=LGBM_N_JOBS,
        verbose=-1,
        eval_metric="multi_logloss",
        **params,
    )
    model.fit(
        X_tr[tr],
        y_tr[tr],
        eval_set=[(X_tr[va], y_tr[va])],
        callbacks=[lgb.early_stopping(EARLY_STOPPING_ROUNDS), lgb.log_evaluation(0)],
    )
    return model, model.predict_proba(X_pred)


def load_target(target: str, features_path: str) -> dict:
    """Загрузка + load-time фильтр + X, ровно как в 4d (fallback group-col — СТОП)."""
    df = T.load_features(features_path)
    if target not in df.columns:
        raise SystemExit(f"STOP: в features нет колонки-цели '{target}'")
    filtered, dropped = T.filter_min_class_samples(df, target, MIN_CLASS_SAMPLES[target])
    T.validate_target_classes(filtered, target)
    group_col, warning = T.resolve_group_col(filtered, T.DEFAULT_GROUP_COL)
    if warning is not None:
        raise SystemExit(f"STOP: group-col fallback сработал ({warning}) — не 4d-протокол")
    if group_col != "dataset_task_id":
        raise SystemExit(f"STOP: group_col='{group_col}' != 'dataset_task_id'")
    feat_cols = T.build_feature_spec(filtered)
    X = filtered[feat_cols].astype(float).to_numpy()
    y = filtered[target].to_numpy()
    groups = filtered[group_col].to_numpy()
    return dict(df=filtered, dropped=dropped, group_col=group_col,
                feat_cols=feat_cols, X=X, y=y, groups=groups)


def run_target(target: str, features_path: str, reports_dir: Path,
               models_dir: Path, log) -> dict:
    from sklearn.metrics import confusion_matrix, f1_score
    from sklearn.model_selection import StratifiedGroupKFold

    t0 = time.time()
    data = load_target(target, features_path)
    X, y, groups, feat_cols = data["X"], data["y"], data["groups"], data["feat_cols"]
    folds_doc = json.loads((REPO_ROOT / REFERENCE_FOLDS / f"{target}_folds.json").read_text())
    if folds_doc["group_col"] != "dataset_task_id" or int(folds_doc["n_splits_applied"]) != 5:
        raise SystemExit(
            f"STOP: 4d folds для {target} несовместимы "
            f"(group_col={folds_doc['group_col']}, n_splits={folds_doc['n_splits_applied']})")
    folds = folds_doc["folds"]
    classes = sorted(map(str, np.unique(y)))
    if sorted(map(str, folds_doc["classes"])) != classes:
        raise SystemExit(f"STOP: классы {target} не совпадают с 4d")
    log(f"[5c] {target}: X={X.shape}, classes={len(classes)}, rows={len(y)}, "
        f"folds={len(folds)}, inner={INNER_SPLITS}, configs={len(CONFIGS)}")

    inner_scores_by_fold: dict[str, list] = {n: [] for n, _ in CONFIGS}
    per_fold = []
    oof_pred = np.empty(len(y), dtype=object)
    model = None
    for fobj in folds:
        tr_idx = np.asarray(fobj["train_idx"])
        te_idx = np.asarray(fobj["test_idx"])
        X_tr, y_tr, g_tr = X[tr_idx], y[tr_idx], groups[tr_idx]
        inner = list(StratifiedGroupKFold(
            n_splits=INNER_SPLITS, shuffle=True, random_state=RANDOM_STATE
        ).split(X_tr, y_tr, groups=g_tr))
        scores = {}
        for name, params in CONFIGS:
            fold_inner = []
            for itr, iva in inner:
                _, proba = fit_lgbm(params, X_tr[itr], y_tr[itr], g_tr[itr], X_tr[iva])
                fold_inner.append(_macro_f1(y_tr[iva], proba, classes))
            scores[name] = float(np.mean(fold_inner))
            inner_scores_by_fold[name].append(scores[name])
        best = max(scores, key=scores.get)
        model, proba_te = fit_lgbm(dict(CONFIGS)[best], X_tr, y_tr, g_tr, X[te_idx])
        f1 = _macro_f1(y[te_idx], proba_te, classes)
        oof_pred[te_idx] = np.asarray(classes, dtype=object)[np.argmax(proba_te, axis=1)]
        n_trees = int(getattr(model, "best_iteration_", 0) or getattr(model, "n_estimators", 0))
        per_fold.append(dict(fold=int(fobj["fold"]), best_config=best,
                             inner_score=scores[best], test_macro_f1=f1,
                             test_top2=_top2(y[te_idx], proba_te, classes),
                             best_iteration=n_trees))
        try:
            model.booster_.save_model(
                str(models_dir / f"{target}_lgbm_fold{int(fobj['fold'])}.txt"))
        except Exception as exc:  # noqa: BLE001
            log(f"[5c] WARNING: модель {target} fold {fobj['fold']} не сохранена: {exc}")
        log(f"[5c] {target} fold {fobj['fold']}: best={best} inner={scores[best]:.4f} "
            f"test_macro-F1={f1:.4f} trees={n_trees}")
    return _write_target_metrics(target, features_path, reports_dir, models_dir,
                                 data, feat_cols, y, folds, classes, per_fold,
                                 oof_pred, inner_scores_by_fold, model, t0, log)


def _write_target_metrics(target, features_path, reports_dir, models_dir, data,
                          feat_cols, y, folds, classes, per_fold, oof_pred,
                          inner_scores_by_fold, model, t0, log) -> dict:
    from sklearn.metrics import confusion_matrix, f1_score

    f1s = [r["test_macro_f1"] for r in per_fold]
    ref = json.loads((REPO_ROOT / REFERENCE_METRICS / f"{target}_lgbm_metrics.json").read_text())
    agg_inner = {n: float(np.mean(v)) for n, v in inner_scores_by_fold.items()}
    metrics = dict(
        target=target, model="lgbm", protocol="nested_grouped_cv",
        group_col=data["group_col"], n_splits=5, inner_splits=INNER_SPLITS,
        features=str(features_path), n_rows=int(len(y)), n_classes=len(classes),
        classes=classes, configs=[n for n, _ in CONFIGS],
        inner_score_by_config=inner_scores_by_fold, config_inner_score_mean=agg_inner,
        global_best_config=max(agg_inner, key=agg_inner.get),
        macro_f1_mean=float(np.mean(f1s)), macro_f1_std=float(np.std(f1s)),
        macro_f1_per_fold=f1s,
        top2_accuracy_mean=float(np.mean([r["test_top2"] for r in per_fold])),
        pooled_macro_f1=float(f1_score(y, oof_pred, average="macro", labels=list(classes))),
        per_fold=per_fold,
        reference_4d_macro_f1_mean=float(ref["macro_f1_mean"]),
        delta_4d_minus_5c=float(ref["macro_f1_mean"] - np.mean(f1s)),
        elapsed_sec=round(time.time() - t0, 1),
    )
    (reports_dir / f"{target}_lgbm_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(confusion_matrix(y, oof_pred, labels=list(classes)),
                 index=classes, columns=classes).to_csv(
        reports_dir / f"{target}_lgbm_confusion.csv")
    pd.DataFrame({"y_true": y, "y_pred": oof_pred}).to_csv(
        reports_dir / f"{target}_lgbm_oof.csv", index=False)
    pd.DataFrame(inner_scores_by_fold, index=[int(f["fold"]) for f in folds]).T.to_csv(
        reports_dir / f"{target}_configs_inner_scores.csv")
    (reports_dir / f"{target}_folds.json").write_text(
        (REPO_ROOT / REFERENCE_FOLDS / f"{target}_folds.json").read_text(), encoding="utf-8")
    try:
        pd.Series(np.asarray(model.feature_importances_, dtype=float),
                  index=feat_cols).sort_values(ascending=False).to_csv(
            reports_dir / f"{target}_lgbm_feature_importance.csv", header=False)
    except Exception:  # noqa: BLE001
        pass
    log(f"[5c] {target}: nested macro-F1 {np.mean(f1s):.4f}±{np.std(f1s):.4f} | "
        f"4d {ref['macro_f1_mean']:.6f} | Δ(4d−5c)={metrics['delta_4d_minus_5c']:+.6f} | "
        f"global_best={metrics['global_best_config']} ({metrics['elapsed_sec']}s)")
    return metrics


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", default="all", choices=TARGETS + ("all",))
    ap.add_argument("--features", default=DEFAULT_FEATURES)
    ap.add_argument("--reports-dir", default=DEFAULT_REPORTS_DIR)
    ap.add_argument("--models-dir", default=DEFAULT_MODELS_DIR)
    args = ap.parse_args()

    reports_dir = REPO_ROOT / args.reports_dir
    models_dir = REPO_ROOT / args.models_dir
    reports_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        print(msg, flush=True)

    targets = TARGETS if args.target == "all" else (args.target,)
    out = {}
    for t in targets:
        out[t] = run_target(t, args.features, reports_dir, models_dir, log)
    (reports_dir / "summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"[5c] summary → {reports_dir / 'summary.json'}")


if __name__ == "__main__":
    main()




