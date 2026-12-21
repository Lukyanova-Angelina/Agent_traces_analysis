#!/usr/bin/env python3
"""
merge_thoughts_v2.py — собрать features_compact_with_thoughts_v2.parquet (фаза T1).

Читает ТОЛЬКО parquet (БД/`.env` не трогает):

* ``--base``      : ``features_compact_with_thoughts_v1_tooltrace_only.parquet``
  (снимок v1-мерджа: из него УДАЛЯЮТСЯ старые thoughts-колонки);
* ``--parts-dir`` : ``thoughts_v2_parts/part_*.parquet`` (выход ``download_thoughts_v2.py``).

Для каждой ``chain_attempt_id`` собирает мысли v2 (сортировка
``chain_attempt_id, step_attempt_id, event_order``), считает те же колонки, что v1
(``n_thoughts``, ``thoughts_json``, ``thoughts_clean_json``, ``n_noise``,
``n_thoughts_clean``) и добавляет ``n_thoughts_source_<event_type>`` (счётчики по
источникам: output / message / thinking).
Пишет ``features_compact_with_thoughts_v2.parquet``.

Семантика очистки (важно для сопоставимости с v1/4b): «шум» v1 воспроизведён
функцией :func:`is_noise`. Проверено на v1-данных: фильтр «raw минус is_noise» дал
РОВНО ``thoughts_clean_json`` — 0 расхождений из 17 857 цепочек. Поэтому
``clean = [t for t in raw if not is_noise(t)]`` (без dedup и без is_meaningful_text,
иначе числа разъедутся с v1).

T1b: в :func:`is_noise` добавлены два префикса, которых НЕ было в v1-очистке, —
``[Previous task context]`` (промт задачи на ``event_order=0``) и ``timestamp=``
(строки-логи ``native``). Проверено по v1-parquet: ни одного вхождения в
``thoughts_json`` (startswith и contains = 0), поэтому на v1-сопоставимых данных
расхождения нет.

Запуск (из корня репозитория):

    python data_postgres/merge_thoughts_v2.py
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

# Путь к модулям проекта (roles_patch — опциональное восстановление 4 колонок).
_REPO = Path(__file__).resolve().parent.parent
if str(_REPO / "src" / "agent_traces") not in sys.path:
    sys.path.insert(0, str(_REPO / "src" / "agent_traces"))

# Старые thoughts-колонки v1, которые пересобираются заново.
THOUGHTS_COLS_V1 = ["n_thoughts", "thoughts_json", "thoughts_clean_json",
                    "n_noise", "n_thoughts_clean"]

# Порядок приоритетов для дедупа при повторных прогонах download (части могут
# содержать один и тот же (chain, step, content) из разных part-файлов).
_SK_PRIO = {"tool_trace": 0, "bridge": 1, "native": 2}
_ET_PRIO = {"output": 0, "message": 1, "thinking": 2}


def is_meaningful_text(text):
    """Мини-копия ``taxonomy.is_meaningful_text`` (len(strip) > 5, не служебный).

    Оставлена для справки/грепа: в очистке ``clean`` НЕ участвует (см. докстринг
    модуля) — иначе числа разъедутся с v1.
    """
    if not isinstance(text, str):
        return False
    s = text.strip()
    return len(s) > 5 and s != "NO_REPLY"


# «Шум» v1: служебные/системные сообщения харнесов и отказы, которые не являются
# мыслями модели. Список восстановлен из v1-parquet (raw минус clean) и проверен.
# T1b-дополнения (НЕ из v1, 0 вхождений в v1-parquet): промт задачи и лог-строки native.
_NOISE_PREFIXES = (
    "[Previous task context]",
    "timestamp=",
    "custom rejected this request as malformed",
    "API call failed after 3 retries",
    "I ran out of steps for this turn",
    "OpenClaw stopped this turn",
    "I cannot help currently because",
    "Я не могу работать с файлами PowerPoint",
)


def is_noise(text):
    """True, если текст — служебный/системный шум (воспроизводит v1-очистку)."""
    if not isinstance(text, str):
        return True
    s = text.strip()
    if s == "NO_REPLY":
        return True
    if "[assistant turn failed before producing content]" in s:
        return True
    if s.startswith("⚠️"):
        return True
    if s.startswith(_NOISE_PREFIXES):
        return True
    if s.startswith("{") and s.endswith("}") and "delivery_control" in s:
        return True
    return False


def _event_col(event_type):
    """Имя колонки-счётчика по event_type: 'opencode.message.completed' ->
    'n_thoughts_source_opencode_message_completed'."""
    key = re.sub(r"[^0-9a-z]+", "_", str(event_type).strip().lower()).strip("_")
    return f"n_thoughts_source_{key or 'unknown'}"



def load_v2_thoughts(parts_dir):
    """Chunked-чтение ``part_*.parquet`` → {chain: [(step, event_order, content, event_type)]}.

    Дедуп по ``(chain_attempt_id, step_attempt_id, content)`` с приоритетом
    stream_kind (tool_trace > bridge > native) и event_type (output > message >
    thinking), затем event_order. Возвращает dict и множество встреченных event_type.
    """
    parts = sorted(Path(parts_dir).glob("part_*.parquet"))
    if not parts:
        raise FileNotFoundError(f"нет part_*.parquet в {parts_dir}")

    best = {}  # key -> (sortkey_tuple, rec)
    event_types = set()
    for part in parts:
        pf = pq.ParquetFile(str(part))
        for batch in pf.iter_batches(batch_size=5000):
            for r in batch.to_pylist():
                chain = r.get("chain_attempt_id")
                content = r.get("content")
                if not chain or content is None:
                    continue
                et = r.get("event_type") or ""
                sk = r.get("stream_kind") or ""
                eo = r.get("event_order")
                eo = eo if isinstance(eo, int) else 0
                key = (chain, r.get("step_attempt_id"), content)
                prio = (_SK_PRIO.get(sk, 99), _ET_PRIO.get(et, 99), eo)
                event_types.add(et)
                if key not in best or prio < best[key][0]:
                    best[key] = (prio, (r.get("step_attempt_id"), eo, content, et))

    by_chain = defaultdict(list)
    for (_chain, _step, _content), (_prio, rec) in best.items():
        by_chain[_chain].append(rec)
    for chain in by_chain:
        by_chain[chain].sort(key=lambda x: (x[0] or "", x[1]))
    return dict(by_chain), event_types


def build_thought_columns(by_chain, chains, event_types):
    """Считает thoughts-колонки для перечисленных ``chains`` → dict колонок."""
    n_thoughts, thoughts_json, thoughts_clean_json = [], [], []
    n_noise, n_clean = [], []
    src_cols = {_event_col(et): [] for et in sorted(event_types)}

    for cid in chains:
        recs = by_chain.get(cid, [])
        raw = [r[2] for r in recs]
        clean = [t for t in raw if not is_noise(t)]
        n_thoughts.append(len(raw))
        thoughts_json.append(json.dumps(raw, ensure_ascii=False))
        thoughts_clean_json.append(json.dumps(clean, ensure_ascii=False))
        n_noise.append(len(raw) - len(clean))
        n_clean.append(len(clean))
        per = defaultdict(int)
        for r in recs:
            per[_event_col(r[3] or "")] += 1
        for col in src_cols:
            src_cols[col].append(per.get(col, 0))

    out = {
        "n_thoughts": n_thoughts,
        "thoughts_json": thoughts_json,
        "thoughts_clean_json": thoughts_clean_json,
        "n_noise": n_noise,
        "n_thoughts_clean": n_clean,
    }
    out.update(src_cols)
    return out


def main():
    ap = argparse.ArgumentParser(description="Собрать features_compact_with_thoughts_v2.parquet.")
    ap.add_argument("--base",
                    default="data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet",
                    help="снимок v1-мерджа (старые thoughts-колонки будут удалены)")
    ap.add_argument("--parts-dir", default="data_postgres/thoughts_v2_parts",
                    help="каталог с part_*.parquet (выход download_thoughts_v2.py)")
    ap.add_argument("--out", default="data_postgres/features_compact_with_thoughts_v2.parquet")
    ap.add_argument("--roles-from", default=None,
                    help="(диагностика) parquet агрегатов ролей: добавить "
                         "восстановленные n_results/n_user_messages/"
                         "n_actions_without_result/frac_actions_without_result")
    ap.add_argument("--actions-from",
                    default="data_postgres/features_compact_all.parquet",
                    help="parquet действий (anti-join по tool_call_id для --roles-from)")
    args = ap.parse_args()

    if not Path(args.base).exists():
        raise SystemExit(
            f"[error] base parquet не найден: {args.base}\n"
            "  Переименуйте снимок v1 (один раз):\n"
            "    mv data_postgres/features_compact_with_thoughts.parquet \\\n"
            "       data_postgres/features_compact_with_thoughts_v1_tooltrace_only.parquet"
        )

    by_chain, event_types = load_v2_thoughts(args.parts_dir)
    print(f"parts: chains_with_thoughts={len(by_chain)}  "
          f"event_types={sorted(event_types)}", flush=True)

    base = pq.read_table(args.base).to_pandas()
    chains = base["chain_attempt_id"].astype(str).tolist()

    drop = [c for c in THOUGHTS_COLS_V1 if c in base.columns]
    base = base.drop(columns=drop)

    cols = build_thought_columns(by_chain, chains, event_types)
    for name, values in cols.items():
        base[name] = values

    # ─── (диагностика) восстановление 4 колонок из roles_v2 ───
    if args.roles_from:
        import roles_patch  # sys.path добавлен выше
        roles_by = roles_patch.load_roles_df(args.roles_from)
        action_tcids = roles_patch.load_action_tcids_from_parquet(
            args.actions_from, base["chain_attempt_id"].astype(str).tolist())
        base, rstats = roles_patch.restore_result_columns(base, roles_by, action_tcids)
        print(f"[merge] roles restored: with_roles={rstats['with_roles']}/{rstats['rows']} "
              f"mean n_results={rstats['mean_n_results']:.2f} (baseline 27.70) "
              f"mean n_user_messages={rstats['mean_n_user_messages']:.3f}", flush=True)

    table = pa.Table.from_pandas(base, preserve_index=False)
    pq.write_table(table, args.out, compression="zstd")

    tot = int(base["n_thoughts"].sum())
    tot_clean = int(base["n_thoughts_clean"].sum())
    tot_noise = int(base["n_noise"].sum())
    src_sums = {c: int(base[c].sum()) for c in cols if c.startswith("n_thoughts_source_")}
    print(f"DONE. out={args.out}  rows={len(base)}  "
          f"sum n_thoughts={tot}  n_thoughts_clean={tot_clean}  n_noise={tot_noise}", flush=True)
    if src_sums:
        print("  n_thoughts_source_*:", src_sums, flush=True)


if __name__ == "__main__":
    main()

