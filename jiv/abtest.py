"""Jiv 1.9.0 A/B test harness for prompts. Works with any async/sync callable "model" (mocked in tests, or a real endpoint).

spec = {"variants": [{"id", "system", "user" (template with {input}) | "messages_fn"}], "cases": [{"id", "input", "checks": [...]}]}
checks (all optional, each one scores 0/1):  {"json": schema|true}  {"contains": [..]}  {"any": [..]}  {"regex": "..."}  {"forbid": [..]}
                                             {"forbid_regex": "..."} {"max_words": n}  {"min_words": n}  {"mcq": n}  {"equals": "..."}  {"starts_with": "..."}
"""
import asyncio, re, statistics
from . import promptkit as PK

def words(t): return len(re.findall(r"\w+", t or ""))

def run_check(chk, out):
    """-> (ok, label)"""
    o = out or ""
    if "json" in chk:
        obj, _ = PK.repair_json(o)
        if obj is None: return False, "json"
        sch = chk["json"] if isinstance(chk["json"], dict) else None
        return (not PK.validate(PK.coerce(obj, sch), sch) if sch else True), "json"
    if "contains" in chk: return all(str(x).lower() in o.lower() for x in chk["contains"]), "contains"
    if "any" in chk: return any(str(x).lower() in o.lower() for x in chk["any"]), "any"
    if "regex" in chk: return bool(re.search(chk["regex"], o, re.I | re.S)), "regex"
    if "forbid" in chk: return not any(str(x).lower() in o.lower() for x in chk["forbid"]), "forbid"
    if "forbid_regex" in chk: return not re.search(chk["forbid_regex"], o, re.I | re.S), "forbid_regex"
    if "max_words" in chk: return words(o) <= int(chk["max_words"]), "max_words"
    if "min_words" in chk: return words(o) >= int(chk["min_words"]), "min_words"
    if "mcq" in chk: return len(re.findall(r"(?im)^\W*(?:\*\*)?answer\b", o)) == int(chk["mcq"]), "mcq"
    if "equals" in chk: return o.strip().lower() == str(chk["equals"]).strip().lower(), "equals"
    if "starts_with" in chk: return o.strip().lower().startswith(str(chk["starts_with"]).lower()), "starts_with"
    return True, "none"

def score(case, out):
    checks = case.get("checks") or []
    if not checks: return 1.0, []
    res = [run_check(c, out) for c in checks]
    return sum(1 for ok, _ in res if ok) / len(res), [{"check": lbl, "ok": ok} for ok, lbl in res]

def build_messages(variant, case):
    if variant.get("messages_fn"): return variant["messages_fn"](case)
    msgs = []
    if variant.get("system"): msgs.append({"role": "system", "content": variant["system"]})
    msgs.append({"role": "user", "content": (variant.get("user") or "{input}").replace("{input}", str(case.get("input", "")))})
    return msgs

async def _call(model, msgs):
    r = model(msgs)
    if asyncio.iscoroutine(r): r = await r
    return str(r or "")

async def run_ab(spec, models, runs=1):
    """models: {name: callable(messages)->text}. Returns {'rows': [...], 'summary': {...}, 'winner': {...}}"""
    rows = []
    for mname, model in models.items():
        for v in spec["variants"]:
            for c in spec["cases"]:
                for r in range(max(1, runs)):
                    try: out = await _call(model, build_messages(v, c)); err = None
                    except Exception as e: out, err = "", str(e)[:120]
                    sc, detail = score(c, out)
                    if err: sc = 0.0                       # a failed call never scores
                    rows.append({"model": mname, "variant": v["id"], "case": c["id"], "run": r, "score": sc, "words": words(out), "chars": len(out), "error": err, "output": out[:1500], "checks": detail})
    return {"rows": rows, **summarize(rows)}

def summarize(rows):
    by = {}
    for r in rows: by.setdefault(r["variant"], []).append(r)
    summ = {v: {"score": round(statistics.mean(x["score"] for x in rs), 3), "pass_rate": round(sum(1 for x in rs if x["score"] >= 1) / len(rs), 3),
                "avg_words": round(statistics.mean(x["words"] for x in rs), 1), "n": len(rs), "errors": sum(1 for x in rs if x["error"])} for v, rs in by.items()}
    per_model = {}
    for r in rows: per_model.setdefault(r["model"], {}).setdefault(r["variant"], []).append(r["score"])
    per_model = {m: {v: round(statistics.mean(s), 3) for v, s in d.items()} for m, d in per_model.items()}
    order = sorted(summ.items(), key=lambda kv: (-kv[1]["score"], kv[1]["avg_words"]))   # higher score first; on a tie the shorter prompt output wins
    win = None
    if order:
        top = order[0]
        tie = len(order) > 1 and abs(order[1][1]["score"] - top[1]["score"]) < 1e-9 and abs(order[1][1]["avg_words"] - top[1]["avg_words"]) < 1e-9
        win = {"variant": None if tie else top[0], "score": top[1]["score"], "tie": tie}
    return {"summary": summ, "per_model": per_model, "winner": win}

def report(result):
    """Plain-text/markdown table."""
    lines = ["| variant | score | pass rate | avg words | errors |", "|---|---|---|---|---|"]
    for v, s in sorted(result["summary"].items(), key=lambda kv: -kv[1]["score"]):
        lines.append(f"| {v} | {s['score']:.2f} | {s['pass_rate']:.0%} | {s['avg_words']} | {s['errors']} |")
    w = result.get("winner") or {}
    lines.append("")
    lines.append("Winner: " + ("tie" if w.get("tie") else f"{w.get('variant')} ({w.get('score'):.2f})" if w.get("variant") else "none"))
    return "\n".join(lines)

# ---------------------------------------------------------------- deterministic mock models (for tests and --mock)
def mock_literal(messages):
    """A 'small model': only follows an explicit JSON contract, otherwise chats around the answer; obeys 'at most N words'."""
    sysu = " ".join(m["content"] for m in messages if m["role"] in ("system", "user"))
    u = messages[-1]["content"]
    want_json = "ONLY one JSON object" in sysu or "ONLY JSON" in sysu
    m = re.search(r"at most (\d+) words", sysu)
    body = '{"name": "Sarah", "deadline": "Friday"}' if want_json else "Sure! Here is what I found: the name is Sarah and the deadline is Friday. Let me know if you need anything else!"
    if "```" not in sysu and want_json and "no markdown" not in sysu.lower(): body = "```json\n" + body + "\n```"
    if m: body = " ".join(body.split()[: int(m.group(1))])
    return body

def mock_chatty(messages):
    """A 'cloud model': always valid JSON when asked at all, otherwise verbose."""
    sysu = " ".join(m["content"] for m in messages)
    if "json" in sysu.lower(): return '{"name": "Sarah", "deadline": "Friday"}'
    return "Certainly! " + "The name is Sarah and the deadline is Friday. " * 6
