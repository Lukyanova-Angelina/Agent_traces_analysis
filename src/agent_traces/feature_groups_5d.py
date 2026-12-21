"""feature_groups_5d.py — фаза 5d: аудит X=124 и схема смысловой группировки/чистки.

Задача 5d (шаг 1-2): разложить X = 124 (``features_v3.parquet``) на смысловые
группы по префиксу/семантике и посчитать по каждой колонке «диагностику»:

  * ``nunique`` (число уникальных значений) → константы;
  * ``std`` / ``min`` / ``max`` / ``mean`` → near-zero-variance;
  * ``n_nan`` / ``frac_nan`` → NaN-паттерн;
  * ``frac_zeros`` → доля нулей;
  * побитовые дубли (одинаковые значения во всех строках);
  * пары ``|corr| > 0.95`` (переиспользуется матрица ``reports/5a/feature_corr_v3_124.csv``).

Скрипт НЕ обучает модели — только аудит и экспорт таблиц в ``reports/5d/``.
Схема группировки/чистки — предложение (см. ``reports/5d/GROUPING_PROPOSAL.md``),
запуск обучения вынесен в отдельный скрипт после согласования.

``train.py`` не правится — переиспользуются ``load_features`` / ``build_feature_spec``.

Запуск:
    PYTHONPATH=$PWD/src python -m agent_traces.feature_groups_5d
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

try:  # обычный запуск: PYTHONPATH содержит <repo>/src
    from agent_traces import train as T
except ModuleNotFoundError:  # ``python src/agent_traces/feature_groups_5d.py``
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent_traces import train as T

REPO_ROOT = T.REPO_ROOT
DEFAULT_FEATURES = "data/processed/features_v3.parquet"
DEFAULT_REPORTS_DIR = "reports/5d"
REFERENCE_CORR = "reports/5a/feature_corr_v3_124.csv"
CORR_THRESHOLD = 0.95
NZV_STD_THRESHOLD = 1e-6

ACT_TYPES = (
    "deciding", "evaluating", "executing", "grounding",
    "learning", "memory", "other", "planning", "retrieval",
)

# --- смысловые группы (по префиксу/семантике) ---
# правится только здесь — единый источник истины для группировки
GROUP_RULES: list[tuple[str, str]] = [
    # (regex, group)
    (r"^act_(deciding|evaluating|executing|grounding|learning|memory|other|planning|retrieval)_(count|frac)$",
     "tax_act"),
    (r"^subact_.+_(count|frac)$", "tax_subact"),
    (r"^frac_(E|P|X|V)$", "nodetype_frac"),
    (r"^frac_(E|V|X|P)_to_(E|V|X|P)$", "transition_frac"),
    (r"^n_(errors|running|success|other_status)$|^frac_(errors|running|success)$",
     "outcome_status"),
    (r"^(chain_completed_fraction|completed_step_count|expected_step_count|full_pass|task_score|n_step_switches)$",
     "completion"),
    (r"^n_(nodes|edges|actions|xepv_bigrams)$|^xepv_len$|^graph_depth$|^branching_(mean|max)$|^n_cycles$|^n_parallel_blocks$|^n_sessions$",
     "graph_size"),
    (r"^(n_execution_chains|longest_execution_chain|avg_execution_chain_length|n_objects|n_objects_revisited|n_repeat_pairs|n_repeat_excess|n_same_object_edges|max_actions_per_object)$",
     "graph_chains_repeat"),
    (r"^(transition_entropy|xepv_entropy_bigram|frac_revisited_actions|longest_same_tool_run)$",
     "entropy_novelty"),
    (r"^(n_results|n_unique_tools|n_other_tools|n_actions_without_result|frac_actions_without_result)$",
     "tools"),
    (r"^(n_thoughts|n_assistant_messages|n_user_messages|n_(planning|reflexive|reasoning|verification|completion|other)_thoughts|frac_(planning|reasoning|verification|completion)_thoughts)$",
     "messages_thoughts"),
]


def group_of(col: str) -> str:
    for rx, g in GROUP_RULES:
        if re.match(rx, col):
            return g
    return "unassigned"


def column_audit(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Поколоночная диагностика X: nunique/std/min/max/mean/NaN/zeros."""
    rows = []
    for c in cols:
        s = df[c]
        num = pd.to_numeric(s, errors="coerce").astype(float)
        n = len(num)
        n_nan = int(num.isna().sum())
        valid = num.dropna()
        rows.append(dict(
            column=c,
            group=group_of(c),
            dtype=str(s.dtype),
            nunique=int(s.nunique(dropna=True)),
            n_nan=n_nan,
            frac_nan=round(n_nan / n, 6),
            n_zeros=int((num == 0).sum()),
            frac_zeros=round(float((num == 0).sum()) / n, 6),
            mean=round(float(valid.mean()), 6) if len(valid) else np.nan,
            std=round(float(valid.std(ddof=0)), 6) if len(valid) else np.nan,
            min=round(float(valid.min()), 6) if len(valid) else np.nan,
            max=round(float(valid.max()), 6) if len(valid) else np.nan,
        ))
    out = pd.DataFrame(rows)
    out["is_constant"] = out["nunique"] <= 1
    out["is_nzv"] = out["std"] <= NZV_STD_THRESHOLD
    return out


def duplicate_groups(df: pd.DataFrame, cols: list[str]) -> list[list[str]]:
    """Побитовые дубли: колонки с идентичными значениями во всех строках."""
    sig: dict[tuple, list[str]] = {}
    for c in cols:
        key = tuple(pd.to_numeric(df[c], errors="coerce").astype(float).fillna(-9999.0).to_numpy())
        sig.setdefault(key, []).append(c)
    return [sorted(v) for v in sig.values() if len(v) > 1]


def corr_pairs(corr: pd.DataFrame, cols: list[str], thr: float):
    import itertools

    out = []
    for a, b in itertools.combinations(cols, 2):
        r = corr.loc[a, b]
        if pd.notna(r) and abs(r) > thr:
            out.append((a, b, float(r)))
    return sorted(out, key=lambda t: -abs(t[2]))


def main() -> None:
    reports_dir = T._resolve(DEFAULT_REPORTS_DIR)
    reports_dir.mkdir(parents=True, exist_ok=True)

    df = T.load_features(DEFAULT_FEATURES)
    x_cols = T.build_feature_spec(df)
    print(f"[5d] features: {DEFAULT_FEATURES} — {len(df)} строк, {len(df.columns)} колонок, X = {len(x_cols)}")

    audit = column_audit(df, x_cols)
    audit.to_csv(reports_dir / "feature_audit_124.csv", index=False)

    # --- сводка по группам ---
    by_group = (audit.groupby("group")
                .agg(n_cols=("column", "size"),
                     n_constant=("is_constant", "sum"),
                     n_nzv=("is_nzv", "sum"),
                     n_nan_cols=("n_nan", lambda s: int((s > 0).sum())))
                .reset_index())
    by_group.to_csv(reports_dir / "feature_groups_summary.csv", index=False)
    print("\n[5d] группы (префикс/семантика):")
    print(by_group.to_string(index=False))

    consts = audit.loc[audit.is_constant, "column"].tolist()
    nzv = audit.loc[audit.is_nzv & ~audit.is_constant, "column"].tolist()
    nan_cols = audit.loc[audit.n_nan > 0].sort_values("n_nan", ascending=False)
    print(f"\n[5d] констант: {len(consts)} → {consts}")
    print(f"[5d] near-zero-var (std<={NZV_STD_THRESHOLD}, не константы): {len(nzv)} → {nzv}")
    print(f"[5d] колонок с NaN: {len(nan_cols)}")
    print(nan_cols[["column", "n_nan", "frac_nan"]].to_string(index=False))

    dup = duplicate_groups(df, x_cols)
    print(f"\n[5d] побитовых дублей (групп): {len(dup)}")
    for g in dup:
        print("   ", g)

    corr_path = REPO_ROOT / REFERENCE_CORR
    if corr_path.exists():
        corr = pd.read_csv(corr_path, index_col=0)
        pairs = corr_pairs(corr, x_cols, CORR_THRESHOLD)
        print(f"\n[5d] пар |corr| > {CORR_THRESHOLD} (из {REFERENCE_CORR}): {len(pairs)}")
        pd.DataFrame(pairs, columns=["col_a", "col_b", "corr"]).to_csv(
            reports_dir / "collinear_pairs_gt095.csv", index=False)
    else:
        print(f"[5d] WARNING: нет {REFERENCE_CORR} — пары не пересчитаны")
    print(f"\n[5d] артефакты → {reports_dir}")


if __name__ == "__main__":
    main()
