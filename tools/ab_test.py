#!/usr/bin/env python3
"""Jiv prompt A/B test harness (1.9.0).

  python tools/ab_test.py --demo                      # built-in demo on deterministic MOCK models (no AI, no network)
  python tools/ab_test.py spec.json --mock            # your spec on the mock models
  python tools/ab_test.py spec.json --base-url http://localhost:11434/v1 --model qwen2.5:3b   # a real OpenAI-compatible endpoint

spec.json: {"variants": [{"id": "a", "system": "...", "user": "... {input} ..."}, ...],
            "cases":    [{"id": "c1", "input": "...", "checks": [{"json": {...}}, {"contains": ["x"]}, {"max_words": 40}]}]}
checks: json, contains, any, regex, forbid, forbid_regex, max_words, min_words, mcq, equals, starts_with
"""
import argparse, asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jiv import abtest as AB, providers as P

DEMO = {"variants": [{"id": "plain", "user": "Extract the name and deadline: {input}"},
                     {"id": "contract", "system": "Reply with ONLY one JSON object with these fields: {\"name\": string, \"deadline\": string}. No markdown, no commentary.", "user": "{input}"}],
        "cases": [{"id": "c1", "input": "Send the report to Sarah by Friday.", "checks": [{"json": {"type": "object", "required": ["name", "deadline"]}}]},
                  {"id": "c2", "input": "Ask Sarah about the budget before Friday.", "checks": [{"json": {"type": "object", "required": ["name", "deadline"]}}, {"max_words": 20}]}]}

def real_model(base, key, model, temperature):
    async def call(msgs):
        out = ""
        async for kind, val in P.stream_chat(base, key, model, msgs, temperature, None, timeout=120):
            if kind == "text": out += val
        return out
    return call

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", nargs="?"); ap.add_argument("--demo", action="store_true"); ap.add_argument("--mock", action="store_true")
    ap.add_argument("--base-url"); ap.add_argument("--model"); ap.add_argument("--key", default=""); ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--temperature", type=float, default=0.2); ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    a = ap.parse_args()
    spec = DEMO if a.demo or not a.spec else json.loads(Path(a.spec).read_text("utf-8"))
    if a.mock or a.demo or not a.base_url: models = {"mock-literal (small)": AB.mock_literal, "mock-chatty (cloud)": AB.mock_chatty}
    else: models = {a.model or "model": real_model(a.base_url, a.key, a.model, a.temperature)}
    res = asyncio.run(AB.run_ab(spec, models, runs=a.runs))
    print(json.dumps(res, indent=1, ensure_ascii=False) if a.json else AB.report(res))
    for m, d in res["per_model"].items(): print(f"  {m}: " + ", ".join(f"{v}={s:.2f}" for v, s in d.items()))

if __name__ == "__main__": main()
