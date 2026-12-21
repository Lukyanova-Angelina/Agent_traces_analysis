"""group_late_fusion_5d.py — фаза 5d: чистка/группировка X=124 + late fusion групп.

Задача 5d (шаги 3-4): проверить, даёт ли **чистка/группировка признаков** X = 124
и **late fusion** смысловых групп прирост относительно канона 4d
(LGBM 0.917609 / 0.975381 / 0.734348; LR 0.865396 / 0.945680 / 0.602947).

Протокол (честное сравнение с 4d):
  * внешние фолды НЕ строятся заново: берутся 1:1 из ``reports/4d/<target>_folds.json``
    (``StratifiedGroupKFold(5, shuffle=True, rs=42)``, group-col ``dataset_task_id``,
    fallback запрещён = СТОП);
  * load-time фильтр классов как в 4d (``bundle=50, harness=50, model_family=10``);
  * модели LR/LGBM — параметры 4d (LR ``max_iter=5000, balanced, lbfgs``; LGBM
    ``n_estimators=300, learning_rate=0.05, num_leaves=31`` + ``early_stopping(50)``
    на внутреннем group-aware val-фолде, ``class_weight='balanced'``).
    Отличие только ``n_jobs=4`` у LGBM (как в 5c: идентичные ``best_iteration``/logloss,
    на этой машине ``-1`` даёт переподписку потоков). ``train.py`` не правится.

Наборы X:
  * ``X_dedup`` = X − 4 константы − 6 лишних побитовых дублей (коллинеарность сохранена);
  * ``X_clean`` = ``5a variant_A kept_cols.txt`` (90) − 4 константы = 86 (остаток
    ``|corr|>0.95`` = 0).

Конфиги (8): C1/C2 single X_dedup (lgbm/lr), C3/C4 single X_clean (lgbm/lr),
C5/C6 late fusion mean/stacking (lgbm, 7 групп на X_clean), C7/C8 то же для lr.

Late fusion:
  * mean — усреднение per-group ``predict_proba`` (классы выровнены);
  * stacking — meta-LR поверх конкатенации per-group OOF-вероятностей, собранных на
    внутреннем group-aware val-фолде (``train._inner_val_split``) внутри outer-train
    (test в обучение meta не попадает).

СТОП-гейт: если любой конфиг даёт ``|Δ| > 0.005`` vs 4d (по любому target) →
``stop_triggered=True`` (эскалация; 4d остаётся каноном, результат — в Appendix).

Артефакты: ``reports/5d/`` и ``models/5d/`` (4b/4c/4d/5a/5c не перезаписываются).

Запуск:
    PYTHONPATH=$PWD/src python -m agent_traces.group_late_fusion_5d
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
    from agent_traces.feature_groups_5d import duplicate_groups, group_of
except ModuleNotFoundError:  # ``python src/agent_traces/group_late_fusion_5d.py``
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent_traces import train as T
    from agent_traces.feature_groups_5d import duplicate_groups, group_of

REPO_ROOT = T.REPO_ROOT
DEFAULT_FEATURES = "data/processed/features_v3.parquet"
DEFAULT_REPORTS_DIR = "reports/5d"
DEFAULT_MODELS_DIR = "models/5d"
REFERENCE_FOLDS = "reports/4d"
REFERENCE_METRICS = "reports/4d"
FIVE_A_KEPT = "reports/5a/variant_A/kept_cols.txt"
TARGETS = ("bundle", "harness", "model_family")
MIN_CLASS_SAMPLES = {"bundle": 50, "harness": 50, "model_family": 10}
RANDOM_STATE = 42
LGBM_N_JOBS = 4
STOP_DELTA = 0.005

# 7 смысловых групп (вариант A): слияние мелких групп feature_groups_5d
COARSE_MERGE = {
    "graph_size": "graph",
    "graph_chains_repeat": "graph",
    "nodetype_frac": "transitions",
    "transition_frac": "transitions",
    "outcome_status": "outcome_completion",
    "completion": "outcome_completion",
    "entropy_novelty": "entropy_tools",
    "tools": "entropy_tools",
}
GROUP_ORDER = (
    "tax_act", "tax_subact", "graph", "transitions",
    "outcome_completion", "entropy_tools", "messages_thoughts",
)

# config: (id, kind, feature_set, model)
CONFIGS = [
    ("C1_dedup_lgbm", "single", "X_dedup", "lgbm"),
    ("C2_dedup_lr", "single", "X_dedup", "lr"),
    ("C3_clean_lgbm", "single", "X_clean", "lgbm"),
    ("C4_clean_lr", "single", "X_clean", "lr"),
    ("C5_fusion_mean_lgbm", "fusion", "X_clean", "lgbm"),
    ("C6_fusion_stack_lgbm", "fusion", "X_clean", "lgbm"),
    ("C7_fusion_mean_lr", "fusion", "X_clean", "lr"),
    ("C8_fusion_stack_lr", "fusion", "X_clean", "lr"),
]


def coarse_group(col: str) -> str:
    return COARSE_MERGE.get(group_of(col), group_of(col))


def fit_model(model_name: str, X_tr, y_tr, X_te, groups_tr):
    """Модель 1:1 с 4d (``train.fit_fold``), но LGBM ``n_jobs=4`` (как в 5c)."""
    if model_name == "lr":
        from sklearn.impute import SimpleImputer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler

        model = Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(max_iter=T.LR_MAX_ITER, class_weight="balanced",
                                       solver="lbfgs", random_state=RANDOM_STATE, n_jobs=-1)),
        ])
        model.fit(X_tr, y_tr)
        return model, model.predict_proba(X_te)
    if model_name == "lgbm":
        import lightgbm as lgb

        tr, va = T._inner_val_split(X_tr, y_tr, groups_tr)
        y_arr = np.asarray(y_tr)
        model = lgb.LGBMClassifier(
            class_weight="balanced", random_state=RANDOM_STATE,
            n_estimators=T.DEFAULT_LGBM_N_ESTIMATORS, learning_rate=0.05,
            num_leaves=31, n_jobs=LGBM_N_JOBS, verbose=-1, eval_metric="multi_logloss",
        )
        model.fit(X_tr[tr], y_arr[tr], eval_set=[(X_tr[va], y_arr[va])],
                  callbacks=[lgb.early_stopping(50), lgb.log_evaluation(0)])
        return model, model.predict_proba(X_te)
    raise ValueError(f"неизвестная модель: {model_name}")


def meta_lr():
    from sklearn.linear_model import LogisticRegression

    return LogisticRegression(max_iter=T.LR_MAX_ITER, class_weight="balanced",
                              solver="lbfgs", random_state=RANDOM_STATE, n_jobs=-1)


def align(proba, model_classes, classes) -> np.ndarray:
    """Выравнивает ``predict_proba`` к глобальному порядку ``classes``."""
    out = np.zeros((proba.shape[0], len(classes)), dtype=float)
    pos = {str(c): i for i, c in enumerate(classes)}
    for j, c in enumerate(model_classes):
        out[:, pos[str(c)]] = proba[:, j]
    return out


def macro_f1(y_true, pred, classes) -> float:
    from sklearn.metrics import f1_score

    return float(f1_score(y_true, pred, labels=list(classes), average="macro", zero_division=0))


def top2(y_true, proba, classes) -> float:
    return float(T._top2_hit(y_true, proba, np.asarray(classes, dtype=object)).mean())


def build_feature_sets(df: pd.DataFrame, log) -> dict:
    """Строит X_dedup / X_clean и 7 групп (вариант A) на очищенном X."""
    x = T.build_feature_spec(df)
    consts = [c for c in x if df[c].nunique(dropna=True) <= 1]
    dup_drop: list[str] = []
    for grp in duplicate_groups(df, x):
        grp = [c for c in grp if c not in set(consts)]
        dup_drop.extend(grp[1:])  # оставляем первый
    dropped = set(consts) | set(dup_drop)
    x_dedup = [c for c in x if c not in dropped]

    kept_a_path = REPO_ROOT / FIVE_A_KEPT
    kept_a = [ln for ln in kept_a_path.read_text(encoding="utf-8").split("\n") if ln.strip()]
    x_clean = [c for c in kept_a if c in set(x) and c not in set(consts)]

    groups = {g: [] for g in GROUP_ORDER}
    for c in x_clean:
        groups[coarse_group(c)].append(c)
    empty = [g for g, cols in groups.items() if not cols]
    if empty:
        raise SystemExit(f"STOP: пустые группы: {empty}")

    log(f"[5d] X={len(x)}; константы={len(consts)} {consts}; "
        f"dup_drop={len(dup_drop)} {dup_drop}")
    log(f"[5d] X_dedup={len(x_dedup)}; X_clean={len(x_clean)}; "
        f"группы(7)={ {g: len(c) for g, c in groups.items()} }")
    return dict(x=x, X_dedup=x_dedup, X_clean=x_clean, constants=consts,
                dup_drop=dup_drop, groups=groups)


def load_folds_classes(target, log):
    folds_doc = json.loads((REPO_ROOT / REFERENCE_FOLDS / f"{target}_folds.json").read_text())
    if folds_doc["group_col"] != "dataset_task_id" or int(folds_doc["n_splits_applied"]) != 5:
        raise SystemExit(f"STOP: 4d folds {target} несовместимы: {folds_doc['group_col']}")
    return folds_doc["folds"], [str(c) for c in folds_doc["classes"]]


def summarize(target, y, classes, per_fold_f1, oof_proba, oof_pred, n_feats, extra=None) -> dict:
    from sklearn.metrics import f1_score

    mask = ~np.isnan(oof_proba).any(axis=1)  # покрытые OOF-строки (в полном прогоне — все)
    ym, pm, probam = y[mask], oof_pred[mask], oof_proba[mask]
    pooled = float(f1_score(ym, pm, labels=list(classes), average="macro", zero_division=0))
    out = dict(
        target=target, n_samples=len(ym), n_classes=len(classes), n_features=int(n_feats),
        macro_f1_mean=float(np.mean(per_fold_f1)), macro_f1_std=float(np.std(per_fold_f1)),
        macro_f1_per_fold=[float(v) for v in per_fold_f1],
        pooled_macro_f1=pooled, top2_accuracy_mean=top2(ym, probam, classes),
    )
    if extra:
        out.update(extra)
    return out


def run_single(target, model_name, feats, df_f, folds, classes, groups, log) -> dict:
    X = df_f[feats].astype(float).to_numpy()
    y = df_f[target].to_numpy()
    n, C = len(y), len(classes)
    oof_proba = np.full((n, C), np.nan)
    oof_pred = np.empty(n, dtype=object)
    per_fold, fold_models = [], []
    for fobj in folds:
        tr = np.asarray(fobj["train_idx"]); te = np.asarray(fobj["test_idx"])
        model, proba = fit_model(model_name, X[tr], y[tr], X[te], groups[tr])
        proba = align(proba, model.classes_, classes)
        oof_proba[te] = proba
        pred = np.asarray(classes, dtype=object)[np.argmax(proba, axis=1)]
        oof_pred[te] = pred
        per_fold.append(macro_f1(y[te], pred, classes))
        fold_models.append(model)
    return dict(per_fold_f1=per_fold, oof_proba=oof_proba, oof_pred=oof_pred,
                fold_models=fold_models, n_feats=len(feats))


def run_fusion(target, model_name, groups7, df_f, folds, classes, groups, log) -> dict:
    """Late fusion: mean prob и stacking на 7 группах (X_clean). Оба — за один проход."""
    y = df_f[target].to_numpy()
    n, C = len(y), len(classes)
    gcols = {g: cols for g, cols in groups7.items() if cols}
    Xg = {g: df_f[cols].astype(float).to_numpy() for g, cols in gcols.items()}
    out = {}
    for kind in ("mean", "stack"):
        out[kind] = dict(oof_proba=np.full((n, C), np.nan), oof_pred=np.empty(n, dtype=object),
                         per_fold_f1=[], meta_models=[], n_feats=sum(len(c) for c in gcols.values()))
    for fobj in folds:
        tr = np.asarray(fobj["train_idx"]); te = np.asarray(fobj["test_idx"])
        Pte = []
        for g in gcols:  # per-group модели, фит на outer-train
            m, proba = fit_model(model_name, Xg[g][tr], y[tr], Xg[g][te], groups[tr])
            Pte.append(align(proba, m.classes_, classes))
        Pmean = np.mean(Pte, axis=0)
        _record(out["mean"], y, te, Pmean, classes)

        first_g = next(iter(gcols))
        tr_i, va_i = T._inner_val_split(Xg[first_g][tr], y[tr], groups[tr])
        meta_tr = []
        for g in gcols:  # meta-признаки обучаются на внутреннем групповом val-фолде
            m_i, proba_va = fit_model(model_name, Xg[g][tr][tr_i], y[tr][tr_i],
                                      Xg[g][tr][va_i], groups[tr][tr_i])
            meta_tr.append(align(proba_va, m_i.classes_, classes))
        meta = meta_lr().fit(np.hstack(meta_tr), y[tr][va_i])
        Pstack = align(meta.predict_proba(np.hstack(Pte)), meta.classes_, classes)
        out["stack"]["meta_models"].append(meta)
        _record(out["stack"], y, te, Pstack, classes)
    return out


def _record(dst, y, te, proba, classes):
    dst["oof_proba"][te] = proba
    pred = np.asarray(classes, dtype=object)[np.argmax(proba, axis=1)]
    dst["oof_pred"][te] = pred
    dst["per_fold_f1"].append(macro_f1(y[te], pred, classes))


def run_target(target, feature_sets, df, reports_dir, models_dir, log) -> dict:
    filtered, dropped_classes = T.filter_min_class_samples(df, target, MIN_CLASS_SAMPLES[target])
    T.validate_target_classes(filtered, target)
    group_col, warning = T.resolve_group_col(filtered, T.DEFAULT_GROUP_COL)
    if warning is not None or group_col != "dataset_task_id":
        raise SystemExit(f"STOP: group-col '{group_col}' (warning={warning}) — не 4d-протокол")
    folds, classes = load_folds_classes(target, log)
    groups = filtered[group_col].to_numpy()
    y = filtered[target].to_numpy()
    if sorted(map(str, np.unique(y))) != list(classes):
        raise SystemExit(f"STOP: классы {target} не совпадают с 4d folds")
    log(f"[5d] {target}: rows={len(y)}, classes={len(classes)}, "
        f"folds={len(folds)}, group_col={group_col}")

    results = {}

    def _emit(cid, kind, model, fset, payload, extra):
        m = summarize(target, y, classes, payload["per_fold_f1"], payload["oof_proba"],
                      payload["oof_pred"], payload["n_feats"], extra)
        m.update(config=cid, kind=kind, model=model, feature_set=fset)
        results[cid] = m
        _save_target_artifacts(target, cid, y, classes, payload, folds, reports_dir, models_dir)
        log(f"[5d] {cid} × {target}: mean {m['macro_f1_mean']:.6f} "
            f"± {m['macro_f1_std']:.6f} (feats={m['n_features']})")

    for cid, kind, fset, model in CONFIGS:
        if kind != "single":
            continue
        feats = feature_sets[fset]
        payload = run_single(target, model, feats, filtered, folds, classes, groups, log)
        _emit(cid, "single", model, fset, payload, extra=dict(fusion=None))

    for model, (cid_mean, cid_stack) in (("lgbm", ("C5_fusion_mean_lgbm", "C6_fusion_stack_lgbm")),
                                         ("lr", ("C7_fusion_mean_lr", "C8_fusion_stack_lr"))):
        fus = run_fusion(target, model, feature_sets["groups"], filtered, folds, classes, groups, log)
        for kind, cid in (("mean", cid_mean), ("stack", cid_stack)):
            p = fus[kind]
            _emit(cid, "fusion", model, "X_clean", p,
                  extra=dict(fusion=kind, groups={g: len(c) for g, c in feature_sets["groups"].items()}))

    return dict(target=target, group_col=group_col, n_classes=len(classes),
                classes=classes, dropped_classes=dropped_classes, results=results)


def _save_target_artifacts(target, cid, y, classes, payload, folds, reports_dir, models_dir):
    import joblib
    from sklearn.metrics import confusion_matrix

    n = len(y)
    fold_ids = np.full(n, -1, dtype=int)
    for i, fobj in enumerate(folds):
        fold_ids[np.asarray(fobj["test_idx"])] = i
    pd.DataFrame({
        "y_true": y, "y_pred": payload["oof_pred"],
        "y_proba_max": np.nanmax(payload["oof_proba"], axis=1), "fold": fold_ids,
    }).to_csv(reports_dir / f"{cid}__{target}__oof.csv", index=False)
    pd.DataFrame(confusion_matrix(y, payload["oof_pred"], labels=list(classes)),
                 index=list(classes), columns=list(classes)).to_csv(
        reports_dir / f"{cid}__{target}__confusion.csv")
    fm, mm = payload.get("fold_models"), payload.get("meta_models")
    if fm or mm:
        models_dir.mkdir(parents=True, exist_ok=True)
        joblib.dump({"config": cid, "target": target, "fold_models": fm, "meta_models": mm},
                    models_dir / f"{cid}__{target}.joblib")


def load_reference(reports_root="reports/4d") -> dict:
    return {
        t: {m: json.loads((REPO_ROOT / reports_root / f"{t}_{m}_metrics.json").read_text())
            for m in ("lr", "lgbm")}
        for t in TARGETS
    }


def build_table(per_target, ref) -> tuple[pd.DataFrame, dict]:
    rows = []
    for cid, kind, fset, model in CONFIGS:
        row = dict(config=cid, kind=kind, feature_set=fset, model=model)
        vals, deltas = [], []
        for t in TARGETS:
            m = per_target[t]["results"][cid]
            row[t] = round(m["macro_f1_mean"], 6)
            d = m["macro_f1_mean"] - ref[t][model]["macro_f1_mean"]
            row[f"delta_{t}"] = round(d, 6)
            vals.append(m["macro_f1_mean"]); deltas.append(d)
        row["mean3"] = round(float(np.mean(vals)), 6)
        ref_mean3 = float(np.mean([ref[t][model]["macro_f1_mean"] for t in TARGETS]))
        row["delta_mean3"] = round(row["mean3"] - ref_mean3, 6)
        row["max_abs_delta"] = round(float(max(abs(d) for d in deltas)), 6)
        row["stop_over_0.005"] = bool(row["max_abs_delta"] > STOP_DELTA)
        rows.append(row)
    tbl = pd.DataFrame(rows)
    best = tbl.loc[tbl["mean3"].idxmax()]
    info = dict(best_config=str(best["config"]), best_mean3=float(best["mean3"]),
                n_configs_over_stop=int(tbl["stop_over_0.005"].sum()),
                stop_triggered=bool(tbl["stop_over_0.005"].any()))
    return tbl, info


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", default="all", choices=TARGETS + ("all",))
    ap.add_argument("--features", default=DEFAULT_FEATURES)
    ap.add_argument("--reports-dir", default=DEFAULT_REPORTS_DIR)
    ap.add_argument("--models-dir", default=DEFAULT_MODELS_DIR)
    args = ap.parse_args()

    reports_dir = T._resolve(args.reports_dir)
    models_dir = T._resolve(args.models_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        print(msg, flush=True)

    df = T.load_features(args.features)
    feature_sets = build_feature_sets(df, log)
    ref = load_reference()
    targets = list(TARGETS) if args.target == "all" else [args.target]

    per_target = {}
    t0 = time.time()
    for t in targets:
        per_target[t] = run_target(t, feature_sets, df, reports_dir, models_dir, log)
        (reports_dir / f"{t}_folds.json").write_text(
            (REPO_ROOT / REFERENCE_FOLDS / f"{t}_folds.json").read_text(), encoding="utf-8")

    tbl, info = build_table(per_target, ref)
    tbl.to_csv(reports_dir / "results_5d.csv", index=False)
    summary = dict(
        features=args.features, protocols=dict(cv="StratifiedGroupKFold(5, shuffle=True, rs=42)",
                                               group_col="dataset_task_id", fallback_allowed=False),
        feature_sets={k: (len(v) if isinstance(v, list) else {g: len(c) for g, c in v.items()})
                      for k, v in feature_sets.items() if k in ("X_dedup", "X_clean", "groups")},
        constants=feature_sets["constants"], dup_drop=feature_sets["dup_drop"],
        reference_4d={t: {m: ref[t][m]["macro_f1_mean"] for m in ("lr", "lgbm")} for t in TARGETS},
        table=[dict(r) for r in tbl.to_dict(orient="records")],
        best_config=info["best_config"], best_mean3=info["best_mean3"],
        stop_triggered=info["stop_triggered"], n_configs_over_stop=info["n_configs_over_stop"],
        per_target=per_target, elapsed_sec=round(time.time() - t0, 1),
    )
    (reports_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log(f"\n[5d] results → {reports_dir / 'results_5d.csv'}")
    log(f"[5d] best по mean(3): {info['best_config']} ({info['best_mean3']:.6f}); "
        f"конфигов с |Δ|>0.005: {info['n_configs_over_stop']}; "
        f"stop_triggered={info['stop_triggered']}; {summary['elapsed_sec']}s")


if __name__ == "__main__":
    main()
