#!/usr/bin/env python3
"""
postpatch_roles.py — быстрый патч уже готового ``chain_features.csv``.

Восстанавливает 4 вырожденные в parquet-режиме колонки X из агрегатов
``roles_v2`` (см. ``src/agent_traces/roles_patch.py`` и
``download_roles_v2.py``):

* ``n_results``;
* ``n_user_messages``;
* ``n_actions_without_result``;
* ``frac_actions_without_result``.

Зачем отдельный скрипт: ``graphectory_pipeline.py`` умеет то же самое флагом
``--roles-from`` (патч пишется сразу после прогона графа), но если
``chain_features.csv`` уже собран — перегонять граф не нужно, хватит этого
патча.

Запуск (из корня репозитория):

    python data_postgres/postpatch_roles.py \
        --chain-features chain_features.csv \
        --roles-from data_postgres/roles_v2.parquet \
        --actions-from data_postgres/features_compact_all.parquet

По умолчанию ``--chain-features`` перезаписывается на месте (можно задать
``--out`` для записи в другой файл).
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src" / "agent_traces"))

import roles_patch  # noqa: E402


def main():
    ap = argparse.ArgumentParser(
        description="Патч chain_features.csv 4 колонками из roles_v2.")
    ap.add_argument("--chain-features", default=str(REPO / "chain_features.csv"),
                    help="граф-выход (default: <repo>/chain_features.csv)")
    ap.add_argument("--roles-from",
                    default=str(REPO / "data_postgres/roles_v2.parquet"),
                    help="parquet агрегатов ролей (download_roles_v2.py)")
    ap.add_argument("--actions-from",
                    default=str(REPO / "data_postgres/features_compact_all.parquet"),
                    help="parquet действий (anti-join по tool_call_id)")
    ap.add_argument("--out", default=None,
                    help="куда писать (default: перезаписать --chain-features)")
    ap.add_argument("--n-actions-col", default="n_actions",
                    help="имя колонки числа действий (знаменатель frac)")
    args = ap.parse_args()

    stats = roles_patch.patch_csv(
        args.chain_features, args.roles_from, args.actions_from,
        out_path=args.out, n_actions_col=args.n_actions_col)
    print(f"[postpatch_roles] out={stats['out']}")
    print(f"  rows={stats['rows']}  with_roles={stats['with_roles']}")
    print(f"  sum(n_results)={stats['sum_n_results']}  "
          f"mean(n_results)={stats['mean_n_results']:.2f} (baseline 27.70)")
    print(f"  sum(n_user_messages)={stats['sum_n_user_messages']}  "
          f"mean={stats['mean_n_user_messages']:.3f} (baseline 1.568)")
    print(f"  sum(n_actions_without_result)="
          f"{stats['sum_n_actions_without_result']}  "
          f"mean(frac_actions_without_result)="
          f"{stats['mean_frac_actions_without_result']:.4f} (baseline 0.029)")
    print("OK")


if __name__ == "__main__":
    main()
