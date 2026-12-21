"""lr_collinearity_5a.py — фаза 5a: чистка коллинеарных пар X и LR-прогон на X_lr.

Задача 5a: анализ пар ``|corr| > 0.95`` в X = 124 (``features_v3.parquet``) и
прогон **только LogisticRegression** на урезанном наборе ``X_lr`` (варианты A/B).

``src/agent_traces/train.py`` НЕ правится: в нём нет флага выбора модели (он всегда
обучает LR + LGBM). Здесь переиспользуются функции ``train.py``
(``load_features``, ``build_feature_spec``, ``filter_min_class_samples``,
``resolve_group_col``, ``resolve_min_class_samples``, ``parse_target_thresholds``,
``make_splits``, ``_run_model(model_name='lr')``), поэтому preprocessing
(``SimpleImputer(median)`` → ``StandardScaler`` → ``LogisticRegression(
max_iter=5000, class_weight='balanced', solver='lbfgs', random_state=42)``), split
(``StratifiedGroupKFold(5, shuffle=True, random_state=42)``, group-col
``dataset_task_id``, **fallback запрещён**) и load-time фильтр классов
(``bundle=50, harness=50, model_family=10``) совпадают с 4d 1:1.
**LightGBM не обучается** — коллинеарность для него не критична.

Варианты ``X_lr`` (оба ⊆ X = 124):
  * ``A`` — строгий: ровно 1 колонка на связный кластер ``|corr| > 0.95``
    (59 колонок в 25 кластерах → dropped 34, ``|X_lr| = 90``, остаточных пар 0);
  * ``B`` — «блоки по правилам»: act_*_frac 8/9 и subact_*_frac 19/20 сохранены
    (act- и subact-уровни для 7 коллинеарных frac-пар остаются оба),
    dropped 27, ``|X_lr| = 97``, остаточных пар 7 (два — побитовые дубли).

Выбор «кого оставить» в кластере: max/mean важности 4d-LR
(``reports/4d/*_lr_feature_importance.csv``), tie → 4d-LGBM, tie → смысл
(act-уровень — родительский в таксономии отчёта; raw count вместо frac).

Выходы: ``reports/5a/`` (+ ``variant_A/``, ``variant_B/``) и ``models/5a/``
(+ ``variant_A/``, ``variant_B/``). Артефакты 4b/4c/4d не перезаписываются.

Запуск:
    python src/agent_traces/lr_collinearity_5a.py --variant all
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

try:  # обычный запуск: PYTHONPATH содержит <repo>/src
    from agent_traces import train as T
except ModuleNotFoundError:  # `python src/agent_traces/lr_collinearity_5a.py ...`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent_traces import train as T

REPO_ROOT = T.REPO_ROOT
DEFAULT_FEATURES = "data/processed/features_v3.parquet"
DEFAULT_REPORTS_DIR = "reports/5a"
DEFAULT_MODELS_DIR = "models/5a"
REFERENCE_REPORTS = "reports/4d"  # канон 4d: сверяем фолды и считаем Δ
CORR_THRESHOLD = 0.95
VARIANTS = ("A", "B")


# --- survivor в каждом кластере (вариант A): 1 колонка на кластер ---
# Приоритет: max/mean важности 4d-LR → 4d-LGBM → смысл (act-уровень, raw count).
CLUSTER_SURVIVOR = {
    "n_edges": "max 4d-LR 2.2232 (@model_family)",
    "act_deciding_count": "count вместо frac: блок act_*_frac sum=1 разорван (важности 0/0)",
    "n_repeat_pairs": "max 4d-LR 1.4461 (@model_family)",
    "n_step_switches": "mean 4d-LR 1.733 > completed_step_count 1.450",
    "act_evaluating_frac": "act-уровень родительской таксономии (побитово == frac_V)",
    "n_other_tools": "max 4d-LR 1.6048 (@harness)",
    "n_assistant_messages": "mean 4d-LR 2.649 > n_thoughts 2.061",
    "n_same_object_edges": "mean 4d-LR 1.121 > n_repeat_excess 0.859",
    "max_actions_per_object": "4d-LGBM 829.2 vs 0 у longest_execution_chain",
    "act_evaluating_count": "act-уровень (важности 4d = 0/0)",
    "act_executing_count": "act-уровень + 4d-LGBM 1023.8",
    "act_grounding_count": "act-уровень + 4d-LGBM 403.0",
    "act_learning_count": "act-уровень (важности 4d = 0/0)",
    "act_memory_count": "act-уровень (важности 4d = 0/0)",
    "act_planning_count": "act-уровень (важности 4d = 0/0)",
    "act_retrieval_count": "act-уровень + 4d-LGBM 901.6",
    "act_executing_frac": "act-уровень (4d-LR 1.7203 vs 1.7165)",
    "act_grounding_frac": "act-уровень (4d-LR 1.006 vs 1.010)",
    "act_learning_frac": "act-уровень (побитово == subact, важности 0)",
    "act_other_frac": "act-уровень (побитово == subact, 4d-LR 1.468 у обоих)",
    "act_planning_frac": "act-уровень (важности 4d = 0/0)",
    "act_retrieval_frac": "act-уровень (4d-LR 1.1963 vs 1.1827)",
    "subact_formulating_workflows_count": "count vs frac (важности 4d = 0/0)",
    "subact_modifying_plans_count": "count vs frac (важности 4d = 0/0)",
    "subact_with_users_count": "count vs frac (важности 4d = 0/0)",
}
# Вариант B: в кластерах-парах act_*_frac ~ subact_*_frac сохраняем ОБА уровня
# (правила «act 8/9» и «subact 19/20» несовместимы со строгим вариантом A).
B_EXTRA_KEEP = (
    "subact_executing_plan_frac",
    "subact_with_digital_environments_frac",
    "subact_updating_reasoning_frac",
    "subact_unknown_frac",
    "subact_decomposing_tasks_frac",
    "subact_from_local_corpus_frac",
    "subact_against_goals_frac",
)
# Вариант B: в трёх внутрисубакт-парах (count ~ frac) оставляем frac, чтобы блок
# subact_*_frac был 19/20.
B_SWAP_KEEP = (
    ("subact_formulating_workflows_count", "subact_formulating_workflows_frac"),
    ("subact_modifying_plans_count", "subact_modifying_plans_frac"),
    ("subact_with_users_count", "subact_with_users_frac"),
)


def corr_matrix(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Pearson-корреляции по подмножеству колонок (pairwise, как ``pandas.corr``)."""
    return df[cols].astype(float).corr(method="pearson")


def collinear_pairs(
    corr: pd.DataFrame, cols: list[str], thr: float
) -> list[tuple[str, str, float]]:
    """Все пары ``(a, b, corr)`` с ``|corr| > thr`` (порядок — как в ``cols``)."""
    out = []
    for a, b in itertools.combinations(cols, 2):
        r = corr.loc[a, b]
        if pd.notna(r) and abs(r) > thr:
            out.append((a, b, float(r)))
    return sorted(out, key=lambda t: -abs(t[2]))


def collinear_clusters(pairs: list[tuple[str, str, float]]) -> list[list[str]]:
    """Связные компоненты графа коллинеарности (union-find), размер > 1."""
    parent: dict[str, str] = {}

    def find(a: str) -> str:
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, _ in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    groups: dict[str, list[str]] = defaultdict(list)
    for c in parent:
        groups[find(c)].append(c)
    return sorted((sorted(v) for v in groups.values() if len(v) > 1), key=len, reverse=True)


def build_variants(x_cols: list[str], clusters: list[list[str]]) -> dict[str, dict]:
    """Собирает ``kept``/``dropped`` для вариантов A и B + проверки состава.

    Проверки: каждый кластер содержит ровно одного survivor из
    :data:`CLUSTER_SURVIVOR`; все решения присутствуют в X; ``kept_A`` ⊂ ``kept_B``.
    """
    survivor = set(CLUSTER_SURVIVOR)
    unknown = survivor - set(x_cols)
    if unknown:
        raise SystemExit(f"STOP: survivor-колонки отсутствуют в X: {sorted(unknown)}")
    for cs in clusters:
        hits = [m for m in cs if m in survivor]
        if len(hits) != 1:
            raise SystemExit(
                f"STOP: кластер {cs}: ожидался ровно один survivor, найдено {hits}"
            )
    members = {m for cs in clusters for m in cs}
    base = [c for c in x_cols if c not in members]

    keep_a = base + [c for c in x_cols if c in survivor]
    swap_drop = {d for d, _ in B_SWAP_KEEP}
    swap_keep = {k for _, k in B_SWAP_KEEP}
    if not swap_drop <= survivor:
        raise SystemExit(f"STOP: B_SWAP_KEEP: {sorted(swap_drop - survivor)} не survivor-колонки")
    if swap_keep & survivor:
        raise SystemExit(f"STOP: B_SWAP_KEEP: {sorted(swap_keep & survivor)} уже survivor")
    extra = set(B_EXTRA_KEEP) | swap_keep
    if not extra <= set(x_cols):
        raise SystemExit(f"STOP: B-колонки отсутствуют в X: {sorted(extra - set(x_cols))}")
    keep_b = base + [c for c in x_cols if (c in survivor and c not in swap_drop) or c in extra]

    out: dict[str, dict] = {}
    for name, kept in (("A", keep_a), ("B", keep_b)):
        if len(set(kept)) != len(kept):
            raise SystemExit(f"STOP: вариант {name}: дубликаты в kept")
        kept = [c for c in x_cols if c in set(kept)]  # порядок как в X
        out[name] = {
            "kept": kept,
            "dropped": [c for c in x_cols if c not in set(kept)],
            "survivor_reason": {c: CLUSTER_SURVIVOR[c] for c in kept if c in survivor},
        }
    # B отличается от A ровно на объявленные решения (swap count→frac + 7 frac-пар)
    expected_diff = set(B_EXTRA_KEEP) | swap_drop | swap_keep
    diff = set(out["B"]["kept"]) ^ set(out["A"]["kept"])
    if diff != expected_diff:
        raise SystemExit(
            f"STOP: отличия kept_B от kept_A не совпали с решениями B: "
            f"лишние {sorted(diff - expected_diff)}, отсутствуют {sorted(expected_diff - diff)}"
        )
    return out


def validate_features(df: pd.DataFrame, kept: list[str], x_cols: list[str], variant: str) -> dict:
    """СТОП-проверки X_lr: подмножество X, NaN-паттерн не хуже 4d, inf = 0."""
    if not set(kept) <= set(x_cols):
        raise SystemExit(f"STOP: X_lr({variant}) не подмножество X ({len(x_cols)})")
    nan_kept = {c for c in kept if df[c].isna().any()}
    nan_all = {c for c in x_cols if df[c].isna().any()}
    if nan_kept - nan_all:
        raise SystemExit(f"STOP: в X_lr({variant}) появились новые NaN-колонки")
    inf_cols = [c for c in kept if np.isinf(df[c].astype(float)).any()]
    if inf_cols:
        raise SystemExit(f"STOP: inf в X_lr({variant}): {inf_cols}")
    return {
        "n_kept": len(kept),
        "n_dropped": len(x_cols) - len(kept),
        "nan_cols_kept": len(nan_kept),
        "nan_cols_x": len(nan_all),
        "inf_cols": len(inf_cols),
    }


def reference_folds_json(target: str) -> dict:
    """``reports/4d/<target>_folds.json`` — эталон фолдов для сверки."""
    p = REPO_ROOT / REFERENCE_REPORTS / f"{target}_folds.json"
    if not p.exists():
        raise SystemExit(f"STOP: нет эталона фолдов 4d: {p}")
    return json.loads(p.read_text(encoding="utf-8"))



def run_variant(
    df: pd.DataFrame, variant: str, kept: list[str], x_cols: list[str],
    targets: list[str], group_col: str, per_target: dict[str, int],
    global_min: int | None, n_splits: int, reports_root: Path, models_root: Path,
) -> dict:
    """LR-CV прогон варианта: те же split / фильтр классов / preprocessing, что в 4d."""
    reports_dir = reports_root / f"variant_{variant}"
    models_dir = models_root / f"variant_{variant}"
    reports_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "kept_cols.txt").write_text("\n".join(kept) + "\n", encoding="utf-8")
    dropped = [c for c in x_cols if c not in set(kept)]
    (reports_dir / "dropped_cols.txt").write_text("\n".join(dropped) + "\n", encoding="utf-8")
    validation = validate_features(df, kept, x_cols, variant)

    results: dict[str, dict] = {}
    for target in targets:
        min_samples, source = T.resolve_min_class_samples(target, per_target, global_min)
        filtered, dropped_classes = T.filter_min_class_samples(df, target, min_samples)
        print(
            f"[5a-{variant}] {target}: до фильтра {len(df)}, после (>= {min_samples}, "
            f"source: {source}) {len(filtered)}, классов {filtered[target].nunique()}, "
            f"отброшено классов: {len(dropped_classes)}"
        )
        X = filtered[kept].astype(float).to_numpy()
        y = filtered[target].to_numpy()
        groups = filtered[group_col].to_numpy()
        classes = np.array(sorted(pd.unique(y)), dtype=object)

        folds, applied_n, notes = T.make_splits(X, y, groups, n_splits, classes)
        if applied_n != n_splits:
            raise SystemExit(
                f"STOP: {variant}/{target}: n_splits применено {applied_n} != {n_splits}"
            )
        ref_test = [f["test_idx"] for f in reference_folds_json(target)["folds"]]
        got_test = [te.tolist() for _, te in folds]
        if ref_test != got_test:
            raise SystemExit(
                f"STOP: {variant}/{target}: фолды не совпали с 4d "
                f"(requested {n_splits}, applied {applied_n})"
            )
        fold_ids = np.full(len(filtered), -1, dtype=int)
        for i, (_, te) in enumerate(folds):
            fold_ids[te] = i
        (reports_dir / f"{target}_folds.json").write_text(
            json.dumps(
                {
                    "target": target, "variant": variant, "group_col": group_col,
                    "n_splits_requested": n_splits, "n_splits_applied": applied_n,
                    "notes": notes, "n_features": len(kept), "identical_to_4d": True,
                    "classes": [str(c) for c in classes],
                    "folds": [
                        {"fold": i, "test_idx": te.tolist()}
                        for i, (_, te) in enumerate(folds)
                    ],
                },
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )

        iters: list[int] = []
        caught: list[str] = []
        orig_fit_fold = T.fit_fold

        def fit_fold_logged(model_name, X_tr, y_tr, X_te, groups_tr, lgbm_n=None):
            """Обёртка вокруг ``train.fit_fold``: пишет ``n_iter_`` LR + warning'и."""
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                model, proba = orig_fit_fold(model_name, X_tr, y_tr, X_te, groups_tr, lgbm_n)
                caught.extend(f"{type(x.message).__name__}: {x.message}" for x in w)
            if model_name == "lr":
                clf = model.named_steps["clf"]
                iters.append(int(np.max(np.atleast_1d(clf.n_iter_))))
            return model, proba

        T.fit_fold = fit_fold_logged
        try:
            res = T._run_model(
                target, "lr", X, y, groups, classes, folds, fold_ids,
                filtered["chain_attempt_id"].astype(str).to_numpy(), kept,
                applied_n, n_splits, min_samples, reports_dir, models_dir,
            )
        finally:
            T.fit_fold = orig_fit_fold

        not_converged = [i for i, it in enumerate(iters) if it >= T.LR_MAX_ITER]
        results[target] = {
            "n_features": len(kept),
            "n_samples": res["metrics"]["n_samples"],
            "n_classes": res["metrics"]["n_classes"],
            "macro_f1_mean": res["metrics"]["macro_f1_mean"],
            "macro_f1_std": res["metrics"]["macro_f1_std"],
            "weighted_f1_mean": res["metrics"]["weighted_f1_mean"],
            "macro_f1_per_fold": res["metrics"]["macro_f1_per_fold"],
            "n_splits": applied_n,
            "n_splits_requested": n_splits,
            "min_class_samples": min_samples,
            "min_class_samples_source": source,
            "dropped_classes": dropped_classes,
            "folds_identical_to_4d": True,
            "fold_sizes": res["metrics"]["fold_sizes"],
            "split_notes": notes,
            "lr_n_iter_per_fold": iters,
            "lr_max_iter": T.LR_MAX_ITER,
            "lr_not_converged_folds": not_converged,
            "warnings": sorted(set(caught)),
            "per_class_recall_mean": res["metrics"]["per_class_recall_mean"],
            "top2_accuracy_mean": res["metrics"]["top2_accuracy_mean"],
        }
        print(
            f"[5a-{variant}] {target}: macro-F1 {res['metrics']['macro_f1_mean']:.4f} "
            f"± {res['metrics']['macro_f1_std']:.4f}; n_iter={iters} "
            f"(max {T.LR_MAX_ITER}); уникальных warning'ов: {len(set(caught))}"
        )

    summary = {
        "variant": variant,
        "features": DEFAULT_FEATURES,
        "x_cols": len(x_cols),
        "kept_cols": len(kept),
        "dropped_cols": len(dropped),
        "kept_cols_list": kept,
        "dropped_cols_list": dropped,
        "validation": validation,
        "targets": results,
    }
    (reports_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    bad = {
        t: r["lr_not_converged_folds"]
        for t, r in results.items() if r["lr_not_converged_folds"]
    }
    if bad:
        raise SystemExit(f"STOP: LR не сошёлся (n_iter_ >= max_iter): {bad}")
    return summary



def write_markdown(summaries: dict[str, dict], out_path: Path, corr_info: dict) -> None:
    """``reports/5a/SUMMARY_5A.md`` — факты прогона + Δ к канону 4d."""
    lines = [
        "# PHASE 5a — сводка фактов (LR на очищенном X_lr)",
        "",
        f"- вход: `{DEFAULT_FEATURES}` — X = {corr_info['n_x']} колонок",
        f"- пар |corr| > {CORR_THRESHOLD}: {corr_info['n_pairs']} → кластеров: "
        f"{corr_info['n_clusters']} (колонок в кластерах: {corr_info['n_in_clusters']})",
        "- модель: только `lr` (LGBM не обучался); preprocessing/CV 1:1 с 4d",
        "- фолды: сверены покомпонентно с `reports/4d/<target>_folds.json`",
        "",
        "| вариант | |X_lr| | dropped | остаточных пар >0.95 | act_*_frac | subact_*_frac |",
        "|---|---|---|---|---|---|",
    ]
    for name, s in summaries.items():
        lines.append(
            f"| {name} | {s['kept_cols']} | {s['dropped_cols']} | "
            f"{corr_info['residual'][name]} | {corr_info['act_frac'][name]} | "
            f"{corr_info['subact_frac'][name]} |"
        )
    lines += [
        "", "## macro-F1 (LR, mean по фолдам)", "",
        "| target | 4d | A | B | Δ(4d−A) | Δ(4d−B) |", "|---|---|---|---|---|---|",
    ]
    ref = corr_info["reference_macro_f1"]
    for target in ref:
        row = [f"| {target} | {ref[target]:.4f} |"]
        deltas = []
        for name in ("A", "B"):
            if name in summaries and target in summaries[name]["targets"]:
                row.append(f" {summaries[name]['targets'][target]['macro_f1_mean']:.4f} |")
                deltas.append(summaries[name]["targets"][target]["macro_f1_mean"] - ref[target])
            else:
                row.append(" — |")
                deltas.append(None)
        lines.append(
            "".join(row) + " " + " | ".join("—" if x is None else f"{x:+.4f}" for x in deltas) + " |"
        )
    lines += [
        "",
        "## Сходимость LR",
        "",
        "| вариант | target | n_iter_ по фолдам | max_iter | не сошлось фолдов |",
        "|---|---|---|---|---|",
    ]
    for name, s in summaries.items():
        for target, r in s["targets"].items():
            lines.append(
                f"| {name} | {target} | {r['lr_n_iter_per_fold']} | {r['lr_max_iter']} | "
                f"{len(r['lr_not_converged_folds'])} |"
            )
    lines.append("")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[5a] сводка → {out_path}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--variant", choices=VARIANTS + ("all",), default="all")
    ap.add_argument("--features", default=DEFAULT_FEATURES)
    ap.add_argument("--target", choices=T.TARGETS + (T.TARGET_ALL,), default=T.TARGET_ALL)
    ap.add_argument("--n-splits", type=int, default=T.DEFAULT_N_SPLITS)
    ap.add_argument("--min-class-samples", type=int, default=None)
    ap.add_argument("--min-class-samples-target", default=T.DEFAULT_MIN_CLASS_SAMPLES_TARGET)
    ap.add_argument("--group-col", default=None)
    ap.add_argument("--reports-dir", default=DEFAULT_REPORTS_DIR)
    ap.add_argument("--models-dir", default=DEFAULT_MODELS_DIR)
    ap.add_argument("--corr-threshold", type=float, default=CORR_THRESHOLD)
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    a = parse_args(argv)
    df = T.load_features(a.features)
    x_cols = T.build_feature_spec(df)
    print(
        f"[5a] features: {a.features} — {len(df)} строк, {len(df.columns)} колонок, "
        f"X = {len(x_cols)}"
    )

    # group-col: fallback на chain_attempt_id запрещён (СТОП-условие 5a).
    requested_group = a.group_col if a.group_col is not None else T.DEFAULT_GROUP_COL
    group_col, group_warning = T.resolve_group_col(df, requested_group, a.group_col is not None)
    if group_col != T.DEFAULT_GROUP_COL:
        raise SystemExit(
            f"STOP: group-col = '{group_col}' (warning: {group_warning}); "
            f"fallback на '{T.FALLBACK_GROUP_COL}' в 5a запрещён"
        )
    print(f"[5a] group-col = {group_col} (fallback не использовался)")

    corr = corr_matrix(df, x_cols)
    pairs = collinear_pairs(corr, x_cols, a.corr_threshold)
    clusters = collinear_clusters(pairs)
    n_in_clusters = sum(len(cs) for cs in clusters)
    print(
        f"[5a] пар |corr| > {a.corr_threshold}: {len(pairs)}; кластеров: {len(clusters)}; "
        f"колонок в кластерах: {n_in_clusters}"
    )
    variants = build_variants(x_cols, clusters)

    reports_root = T._resolve(a.reports_dir)
    models_root = T._resolve(a.models_dir)
    reports_root.mkdir(parents=True, exist_ok=True)
    models_root.mkdir(parents=True, exist_ok=True)
    corr.to_csv(reports_root / "feature_corr_v3_124.csv")
    pd.DataFrame(pairs, columns=["col_a", "col_b", "corr"]).to_csv(
        reports_root / "collinear_pairs_gt095.csv", index=False
    )
    (reports_root / "collinear_clusters.json").write_text(
        json.dumps(
            {
                "threshold": a.corr_threshold,
                "n_x": len(x_cols),
                "n_pairs": len(pairs),
                "clusters": clusters,
                "survivors_variant_A": {
                    c: CLUSTER_SURVIVOR[c] for c in x_cols if c in set(CLUSTER_SURVIVOR)
                },
            },
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )

    targets = list(T.TARGETS) if a.target == T.TARGET_ALL else [a.target]
    per_target = T.parse_target_thresholds(a.min_class_samples_target)
    chosen = list(VARIANTS) if a.variant == "all" else [a.variant]

    summaries: dict[str, dict] = {}
    for name in chosen:
        summaries[name] = run_variant(
            df, name, variants[name]["kept"], x_cols, targets, group_col, per_target,
            a.min_class_samples, a.n_splits, reports_root, models_root,
        )

    # факты для сводки: остаточные пары и состав act/subact-блоков по вариантам
    corr_info: dict = {
        "n_x": len(x_cols), "n_pairs": len(pairs), "n_clusters": len(clusters),
        "n_in_clusters": n_in_clusters, "residual": {}, "act_frac": {},
        "subact_frac": {}, "reference_macro_f1": {},
    }
    for name, s in summaries.items():
        kept = s["kept_cols_list"]
        corr_info["residual"][name] = len(collinear_pairs(corr, kept, a.corr_threshold))
        corr_info["act_frac"][name] = sum(
            1 for c in kept if c.startswith("act_") and c.endswith("_frac")
        )
        corr_info["subact_frac"][name] = sum(
            1 for c in kept if c.startswith("subact_") and c.endswith("_frac")
        )
    for target in targets:
        ref_path = REPO_ROOT / REFERENCE_REPORTS / f"{target}_lr_metrics.json"
        corr_info["reference_macro_f1"][target] = json.loads(
            ref_path.read_text(encoding="utf-8")
        )["macro_f1_mean"]
    write_markdown(summaries, reports_root / "SUMMARY_5A.md", corr_info)
    print(f"[5a] артефакты: {reports_root} , {models_root}")


if __name__ == "__main__":
    main()

