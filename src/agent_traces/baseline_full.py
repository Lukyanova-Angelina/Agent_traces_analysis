"""baseline_full.py — расширенный baseline-прогон на ТЕКУЩЕМ (fallback) сплите.

Назначение
----------
Закрыть часть TBD HONEST-отчёта: посчитать агрегированные метрики, которых НЕ
было в фазе 4b, на ТОМ ЖЕ сплите и ТОЙ ЖЕ модели (LightGBM), что и 4b.

Сплит и модель НЕ меняются: функции берутся напрямую из ``train.py``
(:func:`agent_traces.train.make_splits`, :func:`agent_traces.train.fit_fold`),
поэтому split (``StratifiedGroupKFold``, ``n_splits=5``, ``shuffle=True``,
``random_state=42``, группы = ``chain_attempt_id`` при отсутствии
``dataset_task_id``) и гиперпараметры LightGBM совпадают с 4b.

Считаются (на pooled OOF, один таргет за раз):
  * accuracy (micro-recall);
  * macro precision / recall / F1, weighted-F1;
  * per-class precision / recall / F1 / support;
  * macro ROC-AUC (one-vs-rest);
  * top-2 accuracy;
  * confusion matrix (для сверки с 4b).

Артефакты — ``reports/baseline_full/`` (один файл = один таргет):
  * ``metrics.json``                     — все таргеты + сверка с 4b;
  * ``per_class_<target>.csv``           — per-class P/R/F1/support;
  * ``per_class.csv``                     — то же, объединённо (колонка target);
  * ``confusion_<target>.csv``           — матрица ошибок.

Запуск:
    python src/agent_traces/baseline_full.py
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from agent_traces import train as T  # noqa: E402

MODEL_NAME = "lgbm"  # та же модель, что в 4b (LightGBM)
DEFAULT_OUTDIR = "reports/baseline_full"
DEFAULT_4B_DIR = "reports/4b"


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else REPO_ROOT / p


def compute_metrics(y, y_pred, proba_oof, classes) -> dict:
    """Полный набор метрик по pooled OOF для одной цели."""
    from sklearn.metrics import (
        accuracy_score,
        confusion_matrix,
        precision_recall_fscore_support,
        roc_auc_score,
    )

    y = np.asarray(y, dtype=object)
    y_pred = np.asarray(y_pred, dtype=object)
    classes = np.asarray(classes, dtype=object)

    p_c, r_c, f_c, sup_c = precision_recall_fscore_support(
        y, y_pred, labels=classes, average=None, zero_division=0
    )
    macro_p, macro_r, macro_f, _ = precision_recall_fscore_support(
        y, y_pred, labels=classes, average="macro", zero_division=0
    )
    _, _, weighted_f, _ = precision_recall_fscore_support(
        y, y_pred, labels=classes, average="weighted", zero_division=0
    )

    accuracy = float(accuracy_score(y, y_pred))
    n_classes = len(classes)

    top2 = None
    if n_classes >= 3:
        top2 = float(T._top2_hit(y, proba_oof, classes).mean())

    macro_auc = None
    if n_classes >= 3:
        macro_auc = float(
            roc_auc_score(
                y, proba_oof, multi_class="ovr", average="macro", labels=classes
            )
        )

    cm = confusion_matrix(y, y_pred, labels=classes)
    per_class = {
        str(c): {
            "precision": float(p),
            "recall": float(r),
            "f1": float(f),
            "support": int(s),
        }
        for c, p, r, f, s in zip(classes, p_c, r_c, f_c, sup_c)
    }

    return {
        "accuracy": accuracy,
        "macro_precision": float(macro_p),
        "macro_recall": float(macro_r),
        "macro_f1": float(macro_f),
        "weighted_f1": float(weighted_f),
        "macro_roc_auc_ovr": macro_auc,
        "top2_accuracy": top2,
        "per_class": per_class,
        "_confusion": cm,
    }



def compare_with_4b(target: str, cm, metrics: dict, dir_4b: Path) -> dict:
    """Сверка нашей матрицы и macro-F1 с артефактами фазы 4b (LightGBM)."""
    import pandas as pd  # локально: тяжёлый импорт только для сверки

    check: dict = {"metrics_file": f"{target}_{MODEL_NAME}_metrics.json"}
    cm_path = dir_4b / f"{target}_{MODEL_NAME}_confusion.csv"
    if cm_path.exists():
        cm_4b = pd.read_csv(cm_path, index_col=0)
        a = np.asarray(cm_4b.to_numpy(), dtype=np.int64)
        b = np.asarray(cm, dtype=np.int64)
        same_shape = a.shape == b.shape
        check["confusion_shape_4b"] = list(a.shape)
        check["confusion_shape_now"] = list(b.shape)
        check["confusion_identical"] = bool(same_shape and np.array_equal(a, b))
        if same_shape:
            diff = np.abs(a - b)
            check["confusion_abs_diff_total"] = int(diff.sum())
            check["confusion_max_abs_cell_diff"] = int(diff.max())
            check["confusion_n_cells_different"] = int((diff > 0).sum())
        else:
            check["confusion_identical"] = False
    else:
        check["confusion_identical"] = None
        check["note"] = f"{cm_path.name} не найден"

    m_path = dir_4b / f"{target}_{MODEL_NAME}_metrics.json"
    if m_path.exists():
        m_4b = json.loads(m_path.read_text(encoding="utf-8"))
        check["macro_f1_4b_mean"] = m_4b.get("macro_f1_mean")
        check["macro_f1_4b_pooled"] = m_4b.get("pooled_macro_f1")
        check["macro_f1_now"] = metrics["macro_f1"]
        check["macro_f1_delta_vs_4b_pooled"] = (
            None
            if check.get("macro_f1_4b_pooled") is None
            else metrics["macro_f1"] - check["macro_f1_4b_pooled"]
        )
    return check


def run_target(df, target: str, group_col: str, min_samples: int, dir_4b: Path) -> dict:
    """Полный прогон LightGBM для одной цели: split → OOF → метрики."""
    filtered, _dropped = T.filter_min_class_samples(df, target, min_samples)
    feats = T.build_feature_spec(df)

    X = filtered[feats].astype(float).to_numpy()
    y = filtered[target].to_numpy()
    groups = filtered[group_col].to_numpy()
    classes = np.array(sorted(T.pd.unique(y)), dtype=object)
    n = len(filtered)

    folds, applied_n, notes = T.make_splits(X, y, groups, T.DEFAULT_N_SPLITS, classes)

    from sklearn.metrics import precision_recall_fscore_support

    proba_oof = np.full((n, len(classes)), np.nan, dtype=float)
    y_pred = np.empty(n, dtype=object)
    fold_prf = []
    for tr, te in folds:
        _model, proba_te = T.fit_fold(
            MODEL_NAME, X[tr], y[tr], X[te], groups[tr], T.DEFAULT_LGBM_N_ESTIMATORS
        )
        proba_oof[te] = proba_te
        pred_te = np.asarray(classes, dtype=object)[np.argmax(proba_te, axis=1)]
        y_pred[te] = pred_te
        p_f, r_f, f_f, _ = precision_recall_fscore_support(
            y[te], pred_te, labels=classes, average=None, zero_division=0
        )
        fold_prf.append((p_f, r_f, f_f))

    metrics = compute_metrics(y, y_pred, proba_oof, classes)
    cm = metrics.pop("_confusion")
    check = compare_with_4b(target, cm, metrics, dir_4b)

    # per-fold mean (та же семантика, что per_class_recall_mean в 4b)
    p_mean = np.mean([x[0] for x in fold_prf], axis=0)
    r_mean = np.mean([x[1] for x in fold_prf], axis=0)
    f_mean = np.mean([x[2] for x in fold_prf], axis=0)
    per_class_mean = {
        str(c): {"precision": float(p), "recall": float(r), "f1": float(f)}
        for c, p, r, f in zip(classes, p_mean, r_mean, f_mean)
    }

    print(
        f"[baseline_full] {target}: acc={metrics['accuracy']:.4f} "
        f"macro-P={metrics['macro_precision']:.4f} macro-R={metrics['macro_recall']:.4f} "
        f"macro-F1={metrics['macro_f1']:.4f} wF1={metrics['weighted_f1']:.4f} "
        f"AUROC={metrics['macro_roc_auc_ovr']} top2={metrics['top2_accuracy']} "
        f"| confusion_identical_4b={check.get('confusion_identical')}"
    )

    return {
        "target": target,
        "model": MODEL_NAME,
        "n_samples": int(n),
        "n_classes": int(len(classes)),
        "min_class_samples": int(min_samples),
        "n_splits_applied": int(applied_n),
        "split_notes": notes,
        "classes": [str(c) for c in classes],
        "per_class_mean": per_class_mean,
        **metrics,
        "_confusion": cm,
        "_check": check,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--features", default=T.DEFAULT_FEATURES)
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR)
    ap.add_argument("--dir-4b", default=DEFAULT_4B_DIR)
    a = ap.parse_args()

    import pandas as pd  # локально

    outdir = _resolve(a.outdir)
    dir_4b = _resolve(a.dir_4b)
    outdir.mkdir(parents=True, exist_ok=True)

    df = T.load_features(a.features)
    print(f"[baseline_full] features: {a.features} — {len(df)} строк, {len(df.columns)} колонок")

    requested_group = T.DEFAULT_GROUP_COL
    group_col, warning = T.resolve_group_col(df, requested_group, explicit=False)
    if warning:
        print(f"[baseline_full] WARNING: {warning}")
    print(
        f"[baseline_full] group-col = {group_col} (model={MODEL_NAME}, "
        f"n_splits={T.DEFAULT_N_SPLITS}, random_state={T.RANDOM_STATE})"
    )

    per_target = T.parse_target_thresholds(T.DEFAULT_MIN_CLASS_SAMPLES_TARGET)

    report: dict = {
        "meta": {
            "model": MODEL_NAME,
            "features": str(a.features),
            "n_rows": int(len(df)),
            "n_features_x": int(len(T.build_feature_spec(df))),
            "group_col": group_col,
            "group_col_requested": requested_group,
            "group_warning": warning,
            "n_splits": T.DEFAULT_N_SPLITS,
            "random_state": T.RANDOM_STATE,
            "min_class_samples_target": T.DEFAULT_MIN_CLASS_SAMPLES_TARGET,
            "note": "оценка на текущем сплите (fallback chain_attempt_id), "
            "до пересборки датасета и честного группового split",
        },
        "targets": {},
    }

    per_class_rows = []
    for target in T.TARGETS:
        min_samples, _src = T.resolve_min_class_samples(target, per_target, None)
        res = run_target(df, target, group_col, min_samples, dir_4b)

        cm = res.pop("_confusion")
        check = res.pop("_check")
        res["reproduction_check_vs_4b"] = check
        report["targets"][target] = res

        cm_df = pd.DataFrame(
            cm,
            index=[str(c) for c in res["classes"]],
            columns=[str(c) for c in res["classes"]],
        )
        cm_df.to_csv(outdir / f"confusion_{target}.csv")

        pc_df = pd.DataFrame(
            [
                {
                    "class": c,
                    "precision": v["precision"],
                    "recall": v["recall"],
                    "f1": v["f1"],
                    "support": v["support"],
                    "precision_mean": res["per_class_mean"][c]["precision"],
                    "recall_mean": res["per_class_mean"][c]["recall"],
                    "f1_mean": res["per_class_mean"][c]["f1"],
                }
                for c, v in res["per_class"].items()
            ]
        )
        pc_df.to_csv(outdir / f"per_class_{target}.csv", index=False)
        for row in pc_df.to_dict("records"):
            per_class_rows.append({"target": target, **row})

    pd.DataFrame(per_class_rows).to_csv(outdir / "per_class.csv", index=False)

    (outdir / "metrics.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[baseline_full] артефакты → {outdir}")
    print("[baseline_full] сверка с 4b:")
    for target, res in report["targets"].items():
        chk = res["reproduction_check_vs_4b"]
        print(
            f"    {target}: confusion_identical={chk.get('confusion_identical')}, "
            f"max_cell_diff={chk.get('confusion_max_abs_cell_diff')}, "
            f"macro_f1_now={res['macro_f1']:.4f} vs 4b_pooled={chk.get('macro_f1_4b_pooled')}"
        )


if __name__ == "__main__":
    main()

