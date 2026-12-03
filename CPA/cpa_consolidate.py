
from dotenv import load_dotenv
load_dotenv()

#!/usr/bin/env python3
"""
CPA Шаг 3 v2: консолидация с гарантией покрытия.

Логика:
  1. Загружаем cpa_proposals.jsonl → ok-эпизоды
  2. Первый LLM-запрос: кластеризация → codebook_initial.json
  3. Проверка покрытия: какие метки остались вне aliases?
  4. Второй LLM-запрос: маппинг ТОЛЬКО непокрытых на существующие функции
     (или создание новых, если реально новая функция)
  5. Fallback: fuzzy-matching по verb + noun
  6. Сохраняем codebook_v0.6.json + cpa_labelled.csv
"""
import argparse
import difflib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
import requests


# ─── промпт 1: основная кластеризация ───
SYSTEM_PROMPT_1 = """You are consolidating a codebook of PROCEDURAL FUNCTIONS.

You receive N candidate labels with definitions and occurrence counts.
Cluster them into 18-28 canonical functions.

CRITICAL RULE: Every input label MUST appear in exactly ONE "aliases" list.
If you skip a label, the pipeline fails. Count carefully: if you receive 
48 labels, the sum of len(aliases) across all functions must be exactly 48.

MERGE if same proximal_goal AND same state_change.
KEEP SEPARATE if state_change differs (read vs write vs verify).

Output JSON only:
{
  "version": "v0.5",
  "functions": [
    {
      "canonical_label": "RETRIEVE_DATA_FROM_EXCEL",
      "aliases": ["RETRIEVE_FILE", "READ_EXCEL_FILE", "LOAD_DATAFRAME"],
      "definition": {
        "proximal_goal": "...",
        "principal_output": "...",
        "state_change": "...",
        "preconditions": "..."
      },
      "rationale": "..."
    }
  ]
}"""


# ─── промпт 2: маппинг непокрытых ───
SYSTEM_PROMPT_2 = """You are mapping UNCOVERED labels to an existing codebook.

The codebook below was created by a previous step but MISSED some labels.
Your job: for each uncovered label, assign it to an EXISTING canonical function.

Only create a NEW function if the uncovered label is truly different 
from all existing ones (different proximal_goal AND different state_change).

Output JSON only:
{
  "assignments": [
    {"label": "UNCOVERED_LABEL_1", "canonical": "EXISTING_CANONICAL", "confidence": 0.9},
    {"label": "UNCOVERED_LABEL_2", "canonical": "NEW_FUNCTION_NAME", "confidence": 0.8, "is_new": true}
  ],
  "new_functions": [
    {
      "canonical_label": "NEW_FUNCTION_NAME",
      "aliases": ["UNCOVERED_LABEL_2"],
      "definition": {...}
    }
  ]
}"""


# ─── API ───
def call_api(messages, model, api_key, api_base, timeout=120, max_tokens=6000):
    url = f"{api_base.rstrip('/')}/chat/completions"
    payload = {
        "model": model, "messages": messages,
        "temperature": 0.0, "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {api_key}",
               "Content-Type": "application/json"}
    r = requests.post(url, json=payload, headers=headers, timeout=timeout)
    if r.status_code == 400 and "response_format" in r.text:
        payload.pop("response_format")
        r = requests.post(url, json=payload, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def parse_json(content):
    try:
        return json.loads(content)
    except Exception:
        m = re.search(r"\{.*\}", content, flags=re.S)
        if m:
            return json.loads(m.group(0))
        raise


# ─── fallback: fuzzy-matching ───
def fuzzy_match(uncovered_label, canonical_labels):
    """Если LLM не справился — берём самый похожий по строке."""
    matches = difflib.get_close_matches(
        uncovered_label, canonical_labels, n=1, cutoff=0.4
    )
    return matches[0] if matches else None


# ─── основной проход ───
def stage1_consolidate(groups, api_key, api_base, model):
    candidates_text = []
    for label in sorted(groups, key=lambda x: -len(groups[x])):
        recs = groups[label]
        first = recs[0]["proposal"]
        candidates_text.append(
            f"### {label} (n={len(recs)})\n"
            f"goal: {first.get('proximal_goal','')}\n"
            f"output: {first.get('principal_output','')}\n"
            f"change: {first.get('state_change','')}\n"
            f"precond: {first.get('preconditions','')}\n"
        )

    user_msg = (
        f"Input: {len(groups)} labels. You MUST include ALL of them in aliases.\n\n"
        + "\n".join(candidates_text)
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT_1},
        {"role": "user", "content": user_msg},
    ]
    print(f"[stage1] API: {len(user_msg)} chars, {len(groups)} labels...")
    t0 = time.time()
    content = call_api(messages, model, api_key, api_base)
    print(f"[stage1] {time.time()-t0:.1f}s")
    return parse_json(content)


# ─── второй проход ───
def stage2_cover(uncovered, groups, codebook, api_key, api_base, model):
    existing_funcs = [
        {"canonical": f["canonical_label"],
         "goal": f.get("definition", {}).get("proximal_goal", ""),
         "change": f.get("definition", {}).get("state_change", "")}
        for f in codebook["functions"]
    ]
    uncovered_info = []
    for label in uncovered:
        recs = groups[label]
        first = recs[0]["proposal"]
        uncovered_info.append({
            "label": label,
            "n_occurrences": len(recs),
            "proximal_goal": first.get("proximal_goal", ""),
            "state_change": first.get("state_change", ""),
        })

    user_msg = (
        f"EXISTING CODEBOOK ({len(existing_funcs)} functions):\n"
        f"{json.dumps(existing_funcs, indent=2, ensure_ascii=False)}\n\n"
        f"UNCOVERED LABELS ({len(uncovered_info)}):\n"
        f"{json.dumps(uncovered_info, indent=2, ensure_ascii=False)}\n\n"
        f"Map each uncovered label to existing canonical OR create new if truly different."
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT_2},
        {"role": "user", "content": user_msg},
    ]
    print(f"[stage2] API: {len(uncovered)} uncovered labels...")
    t0 = time.time()
    content = call_api(messages, model, api_key, api_base, max_tokens=4000)
    print(f"[stage2] {time.time()-t0:.1f}s")
    return parse_json(content)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proposals", default="cpa_proposals.jsonl")
    ap.add_argument("--out-codebook", default="codebook_v0.6.json")
    ap.add_argument("--out-labelled", default="cpa_labelled.csv")
    ap.add_argument("--api-key", default=os.environ.get("CPA_API_KEY"))
    ap.add_argument("--api-base", default=os.environ.get("CPA_API_BASE",
                                                         "https://api.openai.com/v1"))
    ap.add_argument("--model", default=os.environ.get("CPA_MODEL", "gpt-4o-mini"))
    args = ap.parse_args()

    if not args.api_key:
        print("[error] CPA_API_KEY не задан", file=sys.stderr)
        sys.exit(1)

    # ─── загрузка ───
    records = [json.loads(l) for l in open(args.proposals, encoding="utf-8") if l.strip()]
    ok = [r for r in records if r["_status"] == "ok"]
    groups = defaultdict(list)
    for r in ok:
        groups[r["proposal"]["cpa_label"]].append(r)
    print(f"[load] {len(ok)} ok-эпизодов, {len(groups)} уникальных меток")

    # ─── stage1 ───
    codebook = stage1_consolidate(groups, args.api_key, args.api_base, args.model)
    funcs = codebook.get("functions", [])
    print(f"[stage1] {len(funcs)} функций, "
          f"{sum(len(f.get('aliases',[])) for f in funcs)} aliases")

    # ─── проверка покрытия ───
    covered = set()
    for f in funcs:
        covered.update(f.get("aliases", []))
    uncovered = set(groups.keys()) - covered
    print(f"[stage1] покрыто {len(covered)}, НЕ покрыто {len(uncovered)}")

    # ─── stage2 ───
    if uncovered:
        stage2 = stage2_cover(uncovered, groups, codebook,
                              args.api_key, args.api_base, args.model)
        assignments = stage2.get("assignments", [])
        new_funcs = stage2.get("new_functions", [])
        print(f"[stage2] {len(assignments)} assignments, "
              f"{len(new_funcs)} new functions")

        # Применить assignments: дописать алиасы в существующие функции
        canon_to_func = {f["canonical_label"]: f for f in funcs}
        for a in assignments:
            canonical = a["canonical"]
            label = a["label"]
            if a.get("is_new") and canonical in {nf["canonical_label"] for nf in new_funcs}:
                continue  # новые функции добавятся ниже
            if canonical in canon_to_func:
                if label not in canon_to_func[canonical].setdefault("aliases", []):
                    canon_to_func[canonical]["aliases"].append(label)

        # Добавить новые функции
        for nf in new_funcs:
            funcs.append(nf)

        codebook["functions"] = funcs
        codebook["version"] = "v0.6"
        print(f"[stage2] итог: {len(funcs)} функций")

    # ─── финальная проверка + fallback ───
    final_covered = set()
    for f in funcs:
        final_covered.update(f.get("aliases", []))
    still_uncovered = set(groups.keys()) - final_covered

    if still_uncovered:
        print(f"[fallback] ещё {len(still_uncovered)} непокрыто — fuzzy-matching")
        canonical_labels = [f["canonical_label"] for f in funcs]
        for label in still_uncovered:
            match = fuzzy_match(label, canonical_labels)
            if match:
                for f in funcs:
                    if f["canonical_label"] == match:
                        f.setdefault("aliases", []).append(label)
                        print(f"  {label:40s} → {match}")
                        break
            else:
                # создаём новую функцию из самой метки
                funcs.append({
                    "canonical_label": label,
                    "aliases": [label],
                    "definition": groups[label][0]["proposal"],
                    "rationale": "Singleton — auto-created by fallback",
                })
                print(f"  {label:40s} → NEW")

    codebook["functions"] = funcs
    with open(args.out_codebook, "w", encoding="utf-8") as f:
        json.dump(codebook, f, indent=2, ensure_ascii=False)
    print(f"[save] {args.out_codebook} ({len(funcs)} функций)")

    # ─── маппинг label → canonical ───
    label_to_canon = {}
    for fn in funcs:
        for alias in fn.get("aliases", []):
            label_to_canon[alias] = fn["canonical_label"]

    # ─── применение к эпизодам ───
    rows = []
    for r in ok:
        original = r["proposal"]["cpa_label"]
        canonical = label_to_canon.get(original, "UNMAPPED")
        rows.append({
            "chain_attempt_id": r["chain_attempt_id"],
            "episode_id": r["episode_id"],
            "harness": r["harness"],
            "model_identifier": r["model_identifier"],
            "tool_name": r["tool_name"],
            "obj": r["obj"],
            "n_actions": r["n_actions"],
            "original_label": original,
            "canonical_label": canonical,
            "confidence": r["proposal"].get("confidence"),
        })
    df = pd.DataFrame(rows)
    df.to_csv(args.out_labelled, index=False)

    n_unmapped = (df["canonical_label"] == "UNMAPPED").sum()
    print(f"\n[save] {args.out_labelled} ({len(df)} строк, UNMAPPED: {n_unmapped})")
    print(f"\n=== Распределение canonical_label ===")
    print(df["canonical_label"].value_counts().to_string())


if __name__ == "__main__":
    main()