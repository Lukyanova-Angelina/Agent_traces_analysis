#!/usr/bin/env python3
"""
CPA Шаг 2: Open Induction — LLM предлагает процедурные функции для эпизодов.

Конфиг через env или CLI:
  CPA_API_KEY  
  CPA_API_BASE 
  CPA_MODEL    

Кэш: cpa_proposals.jsonl (append-only, --resume читает уже сделанные).
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv
load_dotenv()
# ─── промпт ───
SYSTEM_PROMPT = """You are an expert annotator for agent traces.

An EPISODE is a sequence of N consecutive tool calls in an agent trace 
that share the same tool_name and same target object.

Your task: identify the PROCEDURAL FUNCTION this episode performs.

A procedural function is defined by FOUR observable fields:
  1. proximal_goal: what immediate purpose does this action serve?
  2. principal_output: what is the result or product?
  3. state_change: what changes in the environment or data?
  4. preconditions: what must be true before this action makes sense?

IMPORTANT RULES:
- The label MUST be in SCREAMING_SNAKE_CASE (e.g. RETRIEVE_DOCUMENT_SECTION).
- The label MUST NOT contain the tool name (write "RETRIEVE_SECTION", not "READ_FILE").
- n_actions in metadata IS the true count of actions in this episode. 
  If n_actions > 1, do NOT describe the episode as "a single action".
- A single action (n_actions=1) CAN still be a valid procedural function 
  IF the goal is clear from arguments and status is success/completed/requested.
  Only abstain on single action if it is an ERROR with no retry.

WHEN TO ABSTAIN:
- Single action + status=error + no retry in statuses → abstain.
- Pure navigational/mechanical steps (cd, pwd, ls, cd /workspace, 
  git status) → abstain. These are not procedural functions.
- Noise or corrupted trace → abstain.
- BUT: single successful action with clear goal → LABEL it. 
  Example: bash "pip install pandas" → INSTALL_PACKAGE is valid.
  Example: read "source.xlsx" → RETRIEVE_FILE is valid.

Output JSON only:
{
  "abstain": false,
  "cpa_label": "SCREAMING_SNAKE_CASE_NAME",
  "proximal_goal": "...",
  "principal_output": "...",
  "state_change": "...",
  "preconditions": "...",
  "confidence": 0.0-1.0
}

Or for abstain:
{"abstain": true, "reason": "..."}"""

def build_user_prompt(row):
    sample = (row.get("sample_args") or "")[:400]
    return f"""EPISODE METADATA:
- harness: {row['harness']}
- model: {row['model_identifier']}
- step_index: {row['step_index']}
- tool_name: {row['tool_name']}
- object: {row['obj'] or '(none)'}
- n_actions: {row['n_actions']}
- statuses: {row['statuses']}
- unique_arguments: {row['unique_args']}

SAMPLE ARGUMENTS (first action, truncated):
{sample}

Return JSON per the schema."""


# ─── API ───
def call_api(messages, model, api_key, api_base, timeout=60):
    url = f"{api_base.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 600,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    r = requests.post(url, json=payload, headers=headers, timeout=timeout)
    if r.status_code == 400 and "response_format" in r.text:
        # fallback: некоторые API не поддерживают response_format
        payload.pop("response_format")
        r = requests.post(url, json=payload, headers=headers, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    content = data["choices"][0]["message"]["content"]
    return content, data.get("usage", {})


def parse_response(content):
    """Парсит JSON из ответа. Возвращает dict или {'_parse_error': ...}."""
    if not content:
        return {"_parse_error": "empty response"}
    # прямой parse
    try:
        return json.loads(content)
    except Exception:
        pass
    # вытащить JSON из markdown-обёртки
    m = re.search(r"\{.*\}", content, flags=re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return {"_parse_error": content[:200]}


def validate_proposal(p):
    """Проверяет, что ответ соответствует схеме."""
    if "_parse_error" in p:
        return "parse_error"
    if p.get("abstain"):
        return "abstain"
    required = ["cpa_label", "proximal_goal", "principal_output",
                "state_change", "preconditions", "confidence"]
    for k in required:
        if k not in p or not p[k]:
            return f"missing_{k}"
    label = p["cpa_label"]
    if not re.match(r"^[A-Z][A-Z0-9_]+$", label):
        return "bad_label_format"
    return "ok"


# ─── кэш ───
def prompt_hash(row):
    s = f"{row['chain_attempt_id']}|{row['episode_id']}|{SYSTEM_PROMPT[:100]}"
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def load_done(path):
    """Возвращает set episode_id, уже обработанных."""
    done = set()
    p = Path(path)
    if not p.exists():
        return done
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
                if "_parse_error" not in rec:
                    done.add((rec["chain_attempt_id"], rec["episode_id"]))
            except Exception:
                pass
    return done


# ─── main ──
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="cpa_sample.csv")
    ap.add_argument("--out", default="cpa_proposals.jsonl")
    ap.add_argument("--api-key", default=os.environ.get("CPA_API_KEY"))
    ap.add_argument("--api-base", default=os.environ.get("CPA_API_BASE",
                                                         "https://api.openai.com/v1"))
    ap.add_argument("--model", default=os.environ.get("CPA_MODEL", "gpt-4o-mini"))
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--sleep", type=float, default=0.3,
                    help="пауза между запросами (сек)")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()

    if not args.api_key:
        print("[error] CPA_API_KEY не задан. "
              "export CPA_API_KEY=...", file=sys.stderr)
        sys.exit(1)

    print(f"[load] {args.csv}")
    df = pd.read_csv(args.csv)
    print(f"[load] {len(df)} эпизодов")

    done = load_done(args.out) if args.resume else set()
    todo = df[~df.apply(lambda r: (r["chain_attempt_id"], r["episode_id"]) in done, axis=1)]
    if args.limit:
        todo = todo.head(args.limit)
    print(f"[resume] уже сделано: {len(done)}, todo: {len(todo)}")

    if todo.empty:
        print("[done] нечего делать")
        return

    out = open(args.out, "a", encoding="utf-8")
    t0 = time.time()
    stats = {"ok": 0, "abstain": 0, "error": 0, "parse_error": 0}
    total_tokens = 0

    try:
        for i, (_, row) in enumerate(todo.iterrows(), 1):
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(row)},
            ]
            try:
                content, usage = call_api(
                    messages, args.model, args.api_key, args.api_base,
                )
                total_tokens += usage.get("total_tokens", 0)
                proposal = parse_response(content)
                status = validate_proposal(proposal)

                record = {
                    "chain_attempt_id": row["chain_attempt_id"],
                    "episode_id": row["episode_id"],
                    "harness": row["harness"],
                    "model_identifier": row["model_identifier"],
                    "tool_name": row["tool_name"],
                    "obj": row["obj"],
                    "n_actions": row["n_actions"],
                    "statuses": row["statuses"],
                    "_status": status,
                    "proposal": proposal,
                    "_prompt_hash": prompt_hash(row),
                }
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                out.flush()

                if status == "ok":
                    stats["ok"] += 1
                elif status == "abstain":
                    stats["abstain"] += 1
                elif status == "parse_error":
                    stats["parse_error"] += 1
                else:
                    stats["error"] += 1

                label = proposal.get("cpa_label", "—")
                print(f"  [{i}/{len(todo)}] {status:12s}  {label}")

            except requests.HTTPError as e:
                print(f"  [{i}/{len(todo)}] HTTP ERROR: {e}", file=sys.stderr)
                stats["error"] += 1
                time.sleep(2)
            except Exception as e:
                print(f"  [{i}/{len(todo)}] ERROR: {type(e).__name__}: {e}",
                      file=sys.stderr)
                stats["error"] += 1

            if args.sleep > 0:
                time.sleep(args.sleep)

    except KeyboardInterrupt:
        print("\n[interrupt]")
    finally:
        out.close()

    elapsed = time.time() - t0
    print(f"\n[done] {elapsed:.1f}s, ~{total_tokens} tokens")
    print(f"  ok:          {stats['ok']}")
    print(f"  abstain:     {stats['abstain']}")
    print(f"  error:       {stats['error']}")
    print(f"  parse_error: {stats['parse_error']}")
    print(f"[out] {args.out}")


if __name__ == "__main__":
    main()