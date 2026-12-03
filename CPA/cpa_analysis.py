#!/usr/bin/env python3
"""Анализ cpa_proposals_*.jsonl"""
import json
import sys
from collections import Counter, defaultdict

path = sys.argv[1] if len(sys.argv) > 1 else "cpa_proposals.jsonl"

print(f"[load] {path}")
records = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
print(f"[load] {len(records)} записей\n")

# ─── 0. Общая сводка ───
print("=" * 60)
print("СВОДКА")
print("=" * 60)
print(f"Всего эпизодов: {len(records)}")
print(f"Статусы: {dict(Counter(r['_status'] for r in records))}")

ok = [r for r in records if r["_status"] == "ok"]
abstain = [r for r in records if r["_status"] == "abstain"]
print(f"ok:      {len(ok)} ({100*len(ok)/len(records):.1f}%)")
print(f"abstain: {len(abstain)} ({100*len(abstain)/len(records):.1f}%)")

# ─── 1. Распределение меток ───
print("\n" + "=" * 60)
print("МЕТКИ")
print("=" * 60)
labels = [r["proposal"]["cpa_label"] for r in ok]
label_counts = Counter(labels)

print(f"Уникальных меток: {len(label_counts)}")
print(f"Встречаются >1 раза: {sum(1 for c in label_counts.values() if c > 1)}")
print(f"Синглтонов (1 раз):  {sum(1 for c in label_counts.values() if c == 1)}")

print(f"\n=== Топ-30 меток ===")
for label, n in label_counts.most_common(30):
    print(f"  {label:45s} {n}")

# ─── 2. По harness ───
print("\n" + "=" * 60)
print("ПО HARNESS")
print("=" * 60)
harness_ok = Counter(r["harness"] for r in ok)
harness_all = Counter(r["harness"] for r in records)
for h in sorted(harness_all):
    ok_h = harness_ok.get(h, 0)
    print(f"  {h:15s} {ok_h}/{harness_all[h]} ({100*ok_h/harness_all[h]:.0f}% ok)")

# ─── 3. Причины abstain ───
print("\n" + "=" * 60)
print("ABSTAIN — ПРИЧИНЫ")
print("=" * 60)
reasons = [r["proposal"].get("reason", "")[:80] for r in abstain]
for reason, n in Counter(reasons).most_common(10):
    print(f"  {n:3d}  {reason}")

# ─── 4. Проверки ───
print("\n" + "=" * 60)
print("ПРОВЕРКИ")
print("=" * 60)
bad_tool = [r for r in ok
            if r["tool_name"].lower() in r["proposal"]["cpa_label"].lower()]
print(f"Метки с tool_name внутри: {len(bad_tool)}")
for b in bad_tool[:5]:
    print(f"  {b['proposal']['cpa_label']}  (tool={b['tool_name']})")

confs = [r["proposal"].get("confidence", 0) for r in ok]
if confs:
    print(f"Confidence: mean={sum(confs)/len(confs):.2f}, "
          f"min={min(confs):.2f}, max={max(confs):.2f}")

# ─── 5. Группировка по первому слову ───
print("\n" + "=" * 60)
print("ГРУППИРОВКА ПО ПЕРВОМУ СЛОВУ (потенциальные синонимы)")
print("=" * 60)
by_verb = defaultdict(list)
for label in set(labels):
    verb = label.split("_")[0] if "_" in label else label
    by_verb[verb].append(label)

for verb in sorted(by_verb, key=lambda v: -sum(label_counts[l] for l in by_verb[v])):
    labels_in = by_verb[verb]
    total = sum(label_counts[l] for l in labels_in)
    print(f"\n  {verb} ({total} эпизодов, {len(labels_in)} вариантов):")
    for l in sorted(labels_in, key=lambda x: -label_counts[x]):
        print(f"    {l:45s} {label_counts[l]}")