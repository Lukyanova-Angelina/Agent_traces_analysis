"""build_features.py — фаза 4a: подготовка данных для bundle-классификатора.

Собирает единый датасет признаков на одну попытку цепочки (`chain_attempt_id`):
  * граф-признаки из ``chain_features.csv`` (выход ``graphectory_pipeline.py``);
  * агрегаты actonomy/subaction из ``actions_with_taxonomy.csv`` (выход ``taxonomy.py``).

Добавляет метаданные и целевую колонку ``bundle = harness + "_" + model_family``.
Модели НЕ обучаются, split/метрики НЕ делаются (это фаза 4b). БД не используется,
таксономия и граф не пересобираются.

Запуск:
    python src/agent_traces/build_features.py
    python src/agent_traces/build_features.py --out data/processed/features.parquet

ВАЖНО (ограничение фазы 4a). В предоставленных CSV нет view-колонок БД
``model_family``, ``dataset_task_id``, ``is_canary`` (``v_chain_attempts``) — в экспорт
они не попали. Поэтому:

* ``model_family`` выводится из ``model_identifier`` по правилу ``MODEL_FAMILY_RULES``
  и в отчёте помечается как DERIVED (не значение БД);
* ``dataset_task_id`` / ``is_canary`` НЕ выдумываются: колонки добавляются, только если
  реально есть во входе; иначе это фиксируется как известное расхождение.

Parquet-движка (pyarrow/fastparquet) в окружении нет — чтение/запись parquet сделаны
через ``duckdb`` (уже объявленная зависимость проекта).
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd

try:  # фаза 5a: метаданные из parquet (необязательно)
    from parquet_source import load_metadata_df
except ImportError:  # pragma: no cover - parquet_source лежит рядом
    load_metadata_df = None

KEY = "chain_attempt_id"
# Метаданные, которые ставим в начало таблицы (если присутствуют во входе).
META_COLS = [
    "dataset_task_id",
    "harness",
    "model_identifier",
    "model_family",
    "bundle",
    "is_canary",
]

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CHAINS = "chain_features.csv"
DEFAULT_ACTIONS = "CSV/actions_with_taxonomy.csv"
DEFAULT_OUT = "data/processed/features.parquet"
DEFAULT_REPORT = "PHASE4A_REPORT.md"

# Ориентир покрытия (валидных неканареечных попыток ~5480) → окно предупреждений.
ATTEMPTS_WARN_LOW = 5000
ATTEMPTS_WARN_HIGH = 7000
SMALL_CLASS_THRESHOLD = 50

# Правило вывода аналитического семейства модели из ``model_identifier``.
# ВАЖНО: это FALLBACK — приоритет у колонки ``model_family`` из БД (если она есть
# в выгрузке и значение не NULL). Regex применяется только когда колонки нет или
# значение NULL. В фазе 4a колонки в CSV не было, и правило было единственным
# источником; на новых данных (с ростом числа семейств) оно остаётся fallback.
MODEL_FAMILY_RULES = (
    ("gigachat", "gigachat"),
    ("stealth", "stealth"),
    ("glm", "glm"),
    ("kimi", "kimi"),
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("llama", "llama"),
    ("mistral", "mistral"),
    ("gpt", "openai"),
)

_NON_ALNUM = re.compile(r"[^0-9a-z]+")


def _resolve(path: str | Path) -> Path:
    """Абсолютный путь; относительный — от корня репозитория."""
    p = Path(path)
    return p if p.is_absolute() else REPO_ROOT / p


def _slug(name: object) -> str:
    """Нормализация имени колонки: lower case, не-алфанумерика → ``_``."""
    s = _NON_ALNUM.sub("_", str(name).strip().lower()).strip("_")
    return s or "unknown"


def _unique(names: list[str]) -> list[str]:
    """Уникализирует слаги: при коллизии добавляет суффикс ``_2``, ``_3``, ..."""
    seen: dict[str, int] = {}
    out: list[str] = []
    for n in names:
        if n in seen:
            seen[n] += 1
            out.append(f"{n}_{seen[n]}")
        else:
            seen[n] = 0
            out.append(n)
    return out


def classify_model_family(identifier: object) -> str:
    """DERIVED: аналитическое семейство модели по ``model_identifier`` (fallback)."""
    s = str(identifier or "").lower()
    for token, family in MODEL_FAMILY_RULES:
        if token in s:
            return family
    return "other"


def resolve_model_family(df: pd.DataFrame) -> tuple[pd.Series, dict]:
    """Семейство модели: приоритет — колонка ``model_family`` из БД, иначе regex.

    Логика (task «model_family из БД приоритетнее regex»):

    * если во входе есть колонка ``model_family`` и значение не NULL/не пустое —
      берём его как есть (значение из БД);
    * иначе — fallback на regex ``MODEL_FAMILY_RULES`` по ``model_identifier``
      (``classify_model_family``).

    Возвращает ``(family_series, stats)``; ``stats`` — для отчёта: сколько строк
    пришло из БД, сколько через regex, сколько осталось ``other`` (regex не покрыл)
    и список неразрешённых ``model_identifier`` с counts.
    """
    n = len(df)
    if "model_identifier" in df.columns:
        ident = df["model_identifier"]
    else:
        ident = pd.Series([None] * n, index=df.index)

    regex_family = ident.map(classify_model_family)

    from_db = pd.Series(False, index=df.index)
    db_family = None
    if "model_family" in df.columns:
        db_family = df["model_family"]
        # NULL/пусто/литерал "nan" из CSV → значение не из БД, идём в regex.
        non_null = db_family.notna() & db_family.astype(str).str.strip().ne("")
        non_null &= db_family.astype(str).str.strip().str.lower().ne("nan")
        from_db = non_null

    family = regex_family.copy()
    if db_family is not None and bool(from_db.any()):
        family[from_db] = db_family[from_db].astype(str)

    unresolved_mask = (~from_db) & (regex_family.astype(str) == "other")
    unresolved = ident[unresolved_mask].value_counts(dropna=False)

    stats = {
        "total": int(n),
        "has_db_col": "model_family" in df.columns,
        "from_db": int(from_db.sum()),
        "from_regex": int((~from_db).sum()),
        "unknown": int(unresolved_mask.sum()),
        "unresolved": {str(k): int(v) for k, v in unresolved.items()},
    }
    return family, stats


_TRUE_STR = {"t", "true", "1", "yes", "y"}
_FALSE_STR = {"f", "false", "0", "no", "n"}


def to_bool(v):
    """``'t'``/``'f'``/``True``/``False``/``None`` → ``bool``/``None`` (иначе ``None``)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in _TRUE_STR:
        return True
    if s in _FALSE_STR:
        return False
    return None


def model_family_coverage(identifiers) -> tuple[list[tuple[str, str, str]], int]:
    """Покрытие ``MODEL_FAMILY_RULES``: список ``(identifier, family, source)``.

    ``source`` = ``'rule'`` если regex разрешил ``model_identifier``, иначе
    ``'unknown'`` (family = ``other``). Возвращает ``(rows, n_unknown)``.
    """
    uniq = pd.unique(pd.Series(list(identifiers)).dropna())
    rows: list[tuple[str, str, str]] = []
    for ident in uniq:
        fam = classify_model_family(ident)
        rows.append((str(ident), fam, "rule" if fam != "other" else "unknown"))
    rows.sort(key=lambda t: t[0])
    n_unknown = sum(1 for _, _, src in rows if src == "unknown")
    return rows, n_unknown


def load_table(path: Path) -> pd.DataFrame:
    """Читает CSV; падает с понятной ошибкой, если файла нет."""
    if not path.exists():
        raise FileNotFoundError(f"входной CSV не найден: {path}")
    return pd.read_csv(path)


def load_features(path: Path) -> pd.DataFrame:
    """Читает ``features.parquet``. pyarrow/fastparquet нет → fallback на duckdb."""
    if not path.exists():
        raise FileNotFoundError(f"features.parquet не найден: {path}")
    try:
        return pd.read_parquet(path)
    except ImportError:
        import duckdb

        con = duckdb.connect()
        return con.execute("SELECT * FROM read_parquet(?)", [str(path)]).df()


def save_features(df: pd.DataFrame, path: Path) -> None:
    """Пишет ``features.parquet``. pyarrow/fastparquet нет → запись через duckdb."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        df.to_parquet(path, index=False)
    except ImportError:
        import duckdb

        con = duckdb.connect()
        con.register("features_build", df)
        target = str(path).replace("'", "''")  # COPY не принимает путь параметром
        con.execute(f"COPY features_build TO '{target}' (FORMAT PARQUET)")


def build_action_aggregates(actions: pd.DataFrame) -> pd.DataFrame:
    """Один ряд на ``chain_attempt_id``: counts/fractions по actonomy и subaction.

    Доли считаются от общего числа действий (строк) в попытке. Отсутствующие
    действия/субдействия здесь НЕ появляются — нули проставляются после LEFT JOIN
    в :func:`build_features`. ``NaN`` в subaction → категория ``unknown``.
    """
    df = actions[[KEY, "actonomy", "subaction"]].copy()
    df[KEY] = df[KEY].astype(str)
    totals = df.groupby(KEY).size().rename("_n_actions")

    frames = []
    for col, prefix in (("actonomy", "act"), ("subaction", "subact")):
        sub = df[[KEY, col]].copy()
        sub[col] = sub[col].fillna("unknown").astype(str)
        counts = sub.groupby([KEY, col]).size().unstack(fill_value=0)
        counts.columns = _unique([f"{prefix}_{_slug(c)}_count" for c in counts.columns])
        fracs = counts.div(totals, axis=0)
        fracs.columns = [f"{c[: -len('_count')]}_frac" for c in counts.columns]
        frames.extend([counts, fracs])

    agg = pd.concat(frames, axis=1)
    agg.index.name = KEY
    return agg.reset_index()


def build_features(
    chains: pd.DataFrame, actions: pd.DataFrame
) -> tuple[pd.DataFrame, list[str], dict]:
    """LEFT JOIN агрегатов к граф-признакам + ``bundle``.

    Возвращает ``(features, agg_cols, family_stats)``; исходные
    ``harness``/``model_family`` не удаляются. ``model_family`` берётся из БД
    (если колонка есть и значение не NULL), иначе — regex-fallback
    (см. :func:`resolve_model_family`).
    """
    if KEY not in chains.columns:
        raise ValueError(f"в граф-признаках нет ключа {KEY}")

    df = chains.copy()
    df[KEY] = df[KEY].astype(str)

    family, family_stats = resolve_model_family(df)
    df["model_family"] = family
    df["bundle"] = df["harness"].astype(str) + "_" + df["model_family"].astype(str)

    agg = build_action_aggregates(actions)
    agg_cols = [c for c in agg.columns if c != KEY]
    df = df.merge(agg, on=KEY, how="left")
    # отсутствующие действия → 0, а не NaN
    df[agg_cols] = df[agg_cols].fillna(0)
    for c in agg_cols:
        if c.endswith("_count"):
            df[c] = df[c].astype("int64")

    # ключ и метаданные — в начало
    first = [KEY] + [c for c in META_COLS if c in df.columns]
    rest = [c for c in df.columns if c not in first]
    return df[first + rest], agg_cols, family_stats


def validate_features(df: pd.DataFrame) -> list[str]:
    """Проверки: уникальность ключа, отсутствие inf, сводка NaN. Кидает при ошибке."""
    lines: list[str] = []
    n = len(df)
    n_uniq = int(df[KEY].nunique(dropna=True))
    n_dup = n - n_uniq
    lines.append(f"- строк: {n}; уникальных `{KEY}`: {n_uniq}; дублей: {n_dup}")
    if n_dup:
        raise ValueError(f"дубли {KEY}: {n_dup}")

    num = df.select_dtypes(include="number")
    inf_cols = sorted(c for c in num.columns if np.isinf(num[c].to_numpy()).any())
    lines.append(f"- бесконечных значений: {len(inf_cols)} колонок {inf_cols}")
    if inf_cols:
        raise ValueError(f"бесконечные значения в колонках: {inf_cols}")

    nan_share = df.isna().mean()
    nan_cols = nan_share[nan_share > 0].sort_values(ascending=False)
    if len(nan_cols):
        lines.append(f"- колонок с NaN: {len(nan_cols)}")
        for c, v in nan_cols.items():
            lines.append(f"    - `{c}`: {v:.4f}")
    else:
        lines.append("- колонок с NaN: 0")
    return lines



def audit_table(
    df: pd.DataFrame,
    title: str,
    want_cols: tuple[str, ...] = (),
    nan_cols: tuple[str, ...] = (),
) -> list[str]:
    """Аудит одного входного CSV → строки markdown-отчёта."""
    lines = [f"### {title}", ""]
    lines.append(f"- **Строк:** {len(df)}")
    lines.append(f"- **Колонок:** {len(df.columns)}")
    lines.append(f"- **Колонки:** {', '.join(f'`{c}`' for c in df.columns)}")
    has_key = KEY in df.columns
    lines.append(f"- **Ключ `{KEY}`:** {'есть' if has_key else 'ОТСУТСТВУЕТ'}")
    if has_key:
        n_uniq = int(df[KEY].nunique(dropna=True))
        n_dup = len(df) - n_uniq
        lines.append(f"- **Уникальных `{KEY}`:** {n_uniq}; дублей: {n_dup}")
        if n_uniq < ATTEMPTS_WARN_LOW or n_uniq > ATTEMPTS_WARN_HIGH:
            lines.append(
                f"- \u26a0\ufe0f **ПРЕДУПРЕЖДЕНИЕ:** уникальных попыток {n_uniq} вне ориентира "
                f"[{ATTEMPTS_WARN_LOW}; {ATTEMPTS_WARN_HIGH}]."
            )
    for c in want_cols:
        lines.append(f"- **Колонка `{c}`:** {'есть' if c in df.columns else 'ОТСУТСТВУЕТ'}")
    lines.append("")
    lines.append("**Доля NaN по ключевым колонкам:**")
    present = [c for c in nan_cols if c in df.columns]
    if present:
        for c in present:
            lines.append(f"    - `{c}`: {df[c].isna().mean():.4f}")
    else:
        lines.append("    - (нет запрошенных колонок во входе)")
    lines.append("")
    return lines


def class_summary(
    series: pd.Series, top: int = 10, small: int = SMALL_CLASS_THRESHOLD
) -> list[str]:
    """Распределение классов: число классов, top-N, число классов < ``small``."""
    vc = series.value_counts(dropna=False)
    n_small = int((vc < small).sum())
    lines = [f"- классов: **{len(vc)}**; классов с <{small} примерами: **{n_small}**"]
    lines.append(f"- top-{top}:")
    for name, cnt in vc.head(top).items():
        lines.append(f"    - `{name}`: {cnt}")
    return lines


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--chains", default=None,
                    help="[deprecated alias] граф-признаки (chain_features.csv)")
    ap.add_argument("--chain-features", default=DEFAULT_CHAINS,
                    help="граф-признаки (chain_features.csv)")
    ap.add_argument("--actions", default=DEFAULT_ACTIONS, help="действия + таксономия")
    ap.add_argument("--metadata-from", default=None,
                    help="parquet метаданных (dataset_task_id/is_canary/...) — приоритет над chain_features")
    ap.add_argument("--out", default=DEFAULT_OUT, help="куда писать features.parquet")
    ap.add_argument("--report", default=DEFAULT_REPORT, help="markdown-отчёт фазы 4a")
    a = ap.parse_args()

    chains_arg = a.chains if a.chains is not None else a.chain_features
    chains_path = _resolve(chains_arg)
    actions_path = _resolve(a.actions)
    out_path = _resolve(a.out)
    report_path = _resolve(a.report)

    chains = load_table(chains_path)
    actions = load_table(actions_path)

    # ─── фаза 5a: метаданные из parquet (dataset_task_id/is_canary) ───
    meta_stats = {"from": None, "merged_cols": []}
    if a.metadata_from:
        if load_metadata_df is None:
            raise RuntimeError("parquet_source.load_metadata_df недоступен")
        meta_path = _resolve(a.metadata_from)
        meta = load_metadata_df(meta_path)
        meta["chain_attempt_id"] = meta["chain_attempt_id"].astype(str)
        meta_idx = meta.set_index("chain_attempt_id")
        keys = chains[KEY].astype(str)
        for col in ("dataset_task_id", "is_canary"):
            if col in meta_idx.columns:
                mapped = keys.map(meta_idx[col])
                if col in chains.columns:
                    chains[col] = mapped.where(mapped.notna(), chains[col])
                else:
                    chains[col] = mapped
                meta_stats["merged_cols"].append(col)
        meta_stats["from"] = str(a.metadata_from)

    # ─── фаза 5a: full_pass 't'/'f' → bool ───
    if "full_pass" in chains.columns:
        chains["full_pass"] = chains["full_pass"].map(to_bool)

    report: list[str] = ["# PHASE 4a — подготовка данных (bundle-классификатор)", ""]
    report.append("## 1. Аудит входных CSV")
    report.append("")
    report.append(f"- вход графа: `{chains_arg}`")
    report.append(f"- вход действий: `{a.actions}`")
    if a.metadata_from:
        report.append(
            f"- метаданные из parquet: `{a.metadata_from}` "
            f"(перезаписаны колонки: {meta_stats['merged_cols']})"
        )
    report.append("")
    report += audit_table(
        chains,
        f"chain_features ({chains_path.name})",
        want_cols=("harness", "model_family", "dataset_task_id", "is_canary"),
        nan_cols=(
            KEY, "harness", "model_identifier", "model_family", "dataset_task_id",
            "is_canary", "n_actions", "task_score", "full_pass",
        ),
    )
    report += audit_table(
        actions,
        f"actions_with_taxonomy ({actions_path.name})",
        want_cols=("action", "actonomy", "subaction", "coala"),
        nan_cols=(
            KEY, "action", "actonomy", "subaction", "coala",
            "action_status", "harness", "model_identifier",
        ),
    )
    report.append(
        "- ℹ️ Уникальных попыток в actions больше, чем в графе (7956 vs 4127) — это "
        "ожидаемо: таблица действий покрывает ВСЕ попытки (в т.ч. "
        "`valid_for_scoring = FALSE`), а `chain_features.csv` уже отфильтрован; "
        "строк на попытку — по числу действий. «Предупреждение» выше для actions "
        "информационное, ориентир ~5480 относится к валидным попыткам графа."
    )
    report.append("")
    report.append("**Расхождения входов (known gaps фазы 4a):**")
    if "model_family" not in chains.columns:
        report.append(
            "- `model_family` в CSV нет (view-колонка БД) → выведена из `model_identifier` "
            "правилом `MODEL_FAMILY_RULES` (**DERIVED**)."
        )
    for c in ("dataset_task_id", "is_canary"):
        if c not in chains.columns:
            report.append(f"- `{c}` в CSV нет → **не выдумывается**, зафиксировано как gap.")
    report.append("")

    # ─── фаза 5a: harness=unknown (НЕ фильтруем, оставляем как класс) ───
    if "harness" in chains.columns:
        n_total = len(chains)
        n_unknown = int((chains["harness"].astype(str) == "unknown").sum())
        pct = (100.0 * n_unknown / n_total) if n_total else 0.0
        report.append(
            f"- **harness=unknown:** {n_unknown} строк ({pct:.1f}% от всех) — "
            "решение: **оставить как класс** (не фильтруем)."
        )
        report.append("")

    report.append("## 2. Сборка features")
    report.append("")
    features, agg_cols, family_stats = build_features(chains, actions)
    report.append(f"- агрегатов actions/subactions собрано: **{len(agg_cols)}** колонок")
    report.append(f"- примеры имён: {', '.join(f'`{c}`' for c in agg_cols[:4])}, …")
    report.append("")

    report.append("### 2.1. Источник `model_family` (БД vs regex-fallback)")
    report.append("")
    if family_stats["has_db_col"]:
        report.append(
            "- колонка `model_family` **есть** во входе `chain_features.csv`: "
            f"из БД — **{family_stats['from_db']}** строк, "
            f"regex-fallback — **{family_stats['from_regex']}** строк."
        )
    else:
        report.append(
            "- колонки `model_family` во входе **нет** → вся колонка выведена regex-"
            f"правилом `MODEL_FAMILY_RULES` (**{family_stats['from_regex']}** строк, DERIVED)."
        )
    report.append(
        f"- осталось `other` (regex не разрешил `model_identifier`): "
        f"**{family_stats['unknown']}** строк."
    )
    if family_stats["unresolved"]:
        report.append("- неразрешённые `model_identifier` (count):")
        for ident, cnt in sorted(
            family_stats["unresolved"].items(), key=lambda kv: kv[1], reverse=True
        ):
            report.append(f"    - `{ident}`: {cnt}")
    else:
        report.append("- неразрешённых `model_identifier` нет (все разрезолвлены).")
    report.append("")

    report.append("### 2.2. Покрытие `MODEL_FAMILY_RULES`")
    report.append("")
    if "model_identifier" in chains.columns:
        cov_rows, n_uncov = model_family_coverage(chains["model_identifier"])
        n_cov = len(cov_rows) - n_uncov
        report.append(
            f"- всего `model_identifier`: **{len(cov_rows)}**; покрыты правилом: "
            f"**{n_cov}**; `unknown` (regex не разрешил): **{n_uncov}**."
        )
        report.append("")
        report.append("| model_identifier | model_family | source (rule/unknown) |")
        report.append("|---|---|---|")
        for ident, fam, src in cov_rows:
            report.append(f"| `{ident}` | {fam} | {src} |")
        report.append("")
        if n_uncov > 3:
            report.append(
                f"- ⚠️ **`{n_uncov}` > 3 `unknown`** — расширить `MODEL_FAMILY_RULES`."
            )
        else:
            report.append(
                f"- ✅ `unknown`: {n_uncov} — порог предупреждения (>3) не превышен."
            )
    else:
        report.append("- колонки `model_identifier` нет — покрытие не считается.")
    report.append("")

    report.append("## 3. Проверки features.parquet")
    report.append("")
    report += validate_features(features)
    report.append("")

    save_features(features, out_path)
    report.append(
        f"- сохранено: `{a.out}` — {len(features)} строк, {len(features.columns)} колонок"
    )
    report.append("")

    report.append("## 4. Распределение классов (обрезка редких классов НЕ делалась)")
    report.append("")
    for target in ("bundle", "harness", "model_family"):
        if target in features.columns:
            report.append(f"### {target}")
            report += class_summary(features[target])
            report.append("")

    report_path.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"[build_features] features → {out_path}")
    print(f"[build_features] отчёт    → {report_path}")


if __name__ == "__main__":
    main()

