"""Jiv 1.9.0 prompt engineering: per-family templates, task tuning, JSON repair, history compaction, verify, answer length,
prompt library, A/B harness (mock models), pro improver, memory retrieval, runner integration. No network. Run: python tests/test_promptkit.py"""
import asyncio, json, os, sys, tempfile
from pathlib import Path
os.environ["JIV_DATA_DIR"] = tempfile.mkdtemp(prefix="jiv-pk-")
SRC = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(SRC))
from jiv import promptkit as PK, prompt_library as PL, abtest as AB, agent as A, db as D, prompt_improve as PI, learning as LN
res = []
def check(n, c, i=""): res.append(bool(c)); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{str(i)[:500]}]"), flush=True)
class Cfg(dict):
    def get(self, k, d=None): return super().get(k, d)
    def update(self, d): super().update(d)

# ---------------- families
F = lambda m, b="": PK.family_profile(m, b)
for m, fam in [("llama3.2:3b", "llama"), ("qwen2.5:7b", "qwen"), ("qwen3:4b", "qwen3"), ("gemma3:12b", "gemma"), ("mistral-nemo:12b", "mistral"), ("phi4:14b", "phi"),
               ("deepseek-r1:8b", "deepseek-r1"), ("o3-mini", "gpt-reasoning"), ("gpt-4o", "gpt"), ("claude-sonnet-4", "claude"), ("gemini-2.0-flash", "gemini"), ("weird-model", "other")]:
    check(f"family {m} -> {fam}", F(m)["family"] == fam, F(m)["family"])
check("cloud url detected, localhost / LAN are not", PK.is_cloud_url("https://api.openai.com/v1") and not PK.is_cloud_url("http://localhost:11434/v1") and not PK.is_cloud_url("http://192.168.1.5:1234/v1"))
check("small = <= 8B local only", F("llama3.2:3b")["small"] and not F("qwen2.5:32b")["small"] and not F("gpt-4o-mini", "https://api.openai.com/v1")["small"])
msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hello"}]
sh = PK.shape_messages(F("gemma3:4b"), msgs)
check("Gemma: system folded into first user turn, no system role", sh[0]["role"] == "user" and "SYS" in sh[0]["content"] and sh[0]["content"].endswith("hello") and len(sh) == 1, sh)
check("DeepSeek-R1: no system prompt either", PK.shape_messages(F("deepseek-r1:7b"), msgs)[0]["role"] == "user")
check("Llama keeps its system role", PK.shape_messages(F("llama3.2:3b"), msgs) == msgs)
mm = [{"role": "system", "content": "S"}, {"role": "user", "content": [{"type": "text", "text": "what is this"}, {"type": "image_url", "image_url": {"url": "x"}}]}]
check("Gemma + image message keeps the image part", len(PK.shape_messages(F("gemma3:4b"), mm)[0]["content"]) == 2)

# ---------------- tasks + sampling
for q, t in [("write a python function to sort a list", "code"), ("what is the capital of France", "facts"), ("write a poem about rain", "creative"), ("nifty support and resistance levels today", "trading"),
             ("extract the name as JSON", "extract"), ("translate this into Hindi", "translate"), ("summarize this article", "summarize"), ("solve 12*7+3", "math"), ("hello there", "chat"),
             ("write 5 NCLEX MCQs", "mcq")]:
    check(f"task: {q[:34]!r} -> {t}", PK.classify_task(q) == t, PK.classify_task(q))
tn = lambda m, t, ut=0.7, th=False: PK.tune(F(m), t, ut, th)
check("code/facts/extract are low, creative is high, chat keeps the user's value",
      tn("llama3.2:3b", "code")["temperature"] <= 0.2 and tn("llama3.2:3b", "facts")["temperature"] <= 0.3 and tn("llama3.2:3b", "extract")["temperature"] == 0.0
      and tn("llama3.2:3b", "creative")["temperature"] >= 0.85 and tn("llama3.2:3b", "chat", 0.55)["temperature"] == 0.55)
check("Qwen3 thinking is never greedy (>= 0.6)", tn("qwen3:8b", "math", 0.7, True)["temperature"] >= 0.6 and tn("qwen3:8b", "extract", 0.7, True)["temperature"] >= 0.6)
check("DeepSeek-R1 stays within 0.5-0.7", 0.5 <= tn("deepseek-r1:8b", "code")["temperature"] <= 0.7 and 0.5 <= tn("deepseek-r1:8b", "creative")["temperature"] <= 0.7)
check("OpenAI reasoning models: no temperature/top_p sent", tn("o3-mini", "code")["temperature"] is None and tn("o3-mini", "code")["top_p"] is None)
check("tuning off -> the user's temperature", PK.tune(F("llama3.2:3b"), "code", 0.9, enabled=False)["temperature"] == 0.9)

# ---------------- lengths + inline flags
check("short/detailed directives", "brief" in PK.length_directive("short") and "thorough" in PK.length_directive("detailed") and PK.length_directive("normal") == "")
check("auto length: facts get a lead-with-answer rule, code none", "lead with the answer" in PK.length_directive("auto", "facts") and PK.length_directive("auto", "code") == "")
t, f = PK.parse_inline_flags("/short explain DNS")
check("inline /short", t == "explain DNS" and f == {"length": "short"}, (t, f))
t, f = PK.parse_inline_flags("/detailed /check why is the sky blue")
check("stacked flags /detailed /check", t == "why is the sky blue" and f == {"length": "detailed", "verify": True}, (t, f))
check("no flag: text untouched", PK.parse_inline_flags("explain /short things") == ("explain /short things", {}))
check("plan: long multi-part request", PK.needs_plan("First do this.\n1. a\n2. b\n3. c", "code") and not PK.needs_plan("what is 2+2", "math") and not PK.needs_plan("x" * 400, "code", "off"))

# ---------------- budgeted add-ons
small = F("llama3.2:3b"); big = F("gpt-4o", "https://api.openai.com/v1")
ad = PK.addons(small, "code", "short", None, plan=True, budget=1600)
check("add-ons for a small model fit the budget and keep the task guide + length", len(ad["text"]) <= 1600 and "runnable" in ad["text"] and "brief" in ad["text"], len(ad["text"]))
ad2 = PK.addons(small, "code", "short", None, plan=True, budget=420)
check("tiny budget drops the example first, keeps guide + length", "## Example" not in ad2["text"] and "example" in ad2["dropped"] and "guide" in ad2["kept"] and len(ad2["text"]) <= 420, (ad2["kept"], ad2["dropped"], len(ad2["text"])))
check("reasoning models get no few-shot example and no 'think step by step' plan", "## Example" not in PK.addons(F("deepseek-r1:8b"), "code")["text"] and "## Plan" not in PK.addons(F("deepseek-r1:8b"), "code", plan=True)["text"])
check("think instruction: R1/OpenAI-reasoning none, Qwen3 uses /think, Claude 'think thoroughly', Llama the default",
      PK.think_instruction(F("deepseek-r1:8b"), "DEF") == "" and "/think" in PK.think_instruction(F("qwen3:8b"), "DEF") and "thoroughly" in PK.think_instruction(F("claude-3-5-sonnet"), "DEF") and PK.think_instruction(small, "DEF") == "DEF")
check("system budget: small 7.5k chars, cloud larger", PK.system_budget(small) == 7500 and PK.system_budget(big) > 15000)
text, kept, dropped = PK.fit([("a", "x" * 100, 5), ("b", "y" * 100, 1), ("c", "z" * 100, 3)], 210)
check("fit() drops the lowest priority first and keeps order", kept == ["a", "c"] and dropped == ["b"] and text == "x" * 100 + "z" * 100)

# ---------------- JSON repair / validate / ask_json
cases = [('```json\n{"a": 1, "b": [1,2,],}\n```', {"a": 1, "b": [1, 2]}), ("Sure! Here: {'x': 'y', z: True, w: None} hope that helps", {"x": "y", "z": True, "w": None}),
         ('{"name": "Sarah", "deadline": "Friday', {"name": "Sarah", "deadline": "Friday"}), ('<think>{"no":1}</think>{"yes": 2}', {"yes": 2}),
         ('{"a": 1 // comment\n, "b": /* c */ 2}', {"a": 1, "b": 2}), ("{\u201ca\u201d: \u201cb\u201d}", {"a": "b"}), ('{"t": "line1\nline2"}', {"t": "line1\nline2"}),
         ('here you go [1, 2, 3', [1, 2, 3]), ('{"a": {"b": [1, {"c": 2}]}}', {"a": {"b": [1, {"c": 2}]}})]
for raw, want in cases:
    got, rep = PK.repair_json(raw)
    check(f"repair_json {raw[:34]!r}", got == want, got)
check("clean JSON is not flagged as repaired", PK.repair_json('{"a":1}') == ({"a": 1}, False))
check("no JSON -> None", PK.repair_json("sorry, no idea")[0] is None and PK.repair_json("")[0] is None)
check("want='array' skips an object", PK.repair_json('{"a":1} [2]', "array")[0] == [2])
SCH = {"type": "object", "required": ["name", "n"], "properties": {"name": {"type": "string"}, "n": {"type": "integer", "minimum": 1}, "tag": {"enum": ["a", "b"]}}}
check("validate: ok / missing / type / enum / minimum", PK.validate({"name": "x", "n": 2}, SCH) == [] and PK.validate({"name": "x"}, SCH) == ["$.n: missing"] and PK.validate({"name": 5, "n": 2}, SCH) and PK.validate({"name": "x", "n": 2, "tag": "z"}, SCH) and PK.validate({"name": "x", "n": 0}, SCH))
check("coerce '3' -> 3", PK.coerce({"name": "x", "n": "3"}, SCH)["n"] == 3)
calls = []
async def flaky(msgs):
    calls.append(msgs); return "no json at all" if len(calls) == 1 else '```json\n{"name": "ok", "n": "2",}\n```'
r = asyncio.run(PK.ask_json(flaky, [{"role": "user", "content": "q"}], SCH))
check("ask_json re-asks once with the exact problem, then succeeds (repaired + coerced)", r["ok"] and r["attempts"] == 2 and r["obj"]["n"] == 2 and "not valid" in calls[1][-1]["content"], r)
async def never(msgs): return "nope"
r = asyncio.run(PK.ask_json(never, [{"role": "user", "content": "q"}], SCH, retries=1))
check("ask_json gives up after retries without raising", not r["ok"] and r["attempts"] == 2)
check("json_instruction states the contract", "ONLY one JSON object" in PK.json_instruction(SCH))

# ---------------- long chat compaction
def chat(n, size=300):
    out = []
    for i in range(n): out += [{"role": "user", "content": f"question {i}: " + "x" * size}, {"role": "assistant", "content": f"Answer {i}. " + "y" * size}]
    return out
h = chat(30)
check("under budget: untouched", PK.compact_history(h[:6], 10000)[0] == h[:6])
c, info = PK.compact_history(h, 6000)
check("over budget: older turns -> one summary pair; newest kept verbatim", info["compacted"] and c[0]["role"] == "user" and "Summary of our earlier" in c[0]["content"] and c[1]["role"] == "assistant" and c[2]["content"] == h[-2 * 1]["content"] or c[-1] == h[-1], info)
check("result fits the budget", PK.history_chars(c) <= 6000, PK.history_chars(c))
check("alternation preserved (user/assistant strictly alternating)", all(c[i]["role"] != c[i + 1]["role"] for i in range(len(c) - 1)))
check("last user turn always kept", c[-2] == h[-2] and c[-1] == h[-1])
tool_chat = chat(10) + [{"role": "user", "content": "run it " + "x" * 3000}, {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
                        {"role": "tool", "tool_call_id": "1", "content": "ok " + "z" * 3000}, {"role": "assistant", "content": "done"}]
c, info = PK.compact_history(tool_chat, 5000)
roles = [m["role"] for m in c]
check("cut only at a user boundary: tool call and its result stay together", info["compacted"] and ("tool" not in roles or roles[roles.index("tool") - 1] == "assistant") and c[2]["role"] == "user", roles)
check("extractive summary is bounded and keeps the user's questions", len(PK.extractive_summary(h, 800)) <= 900 and "question" in PK.extractive_summary(h, 800))
check("context budget by model size", PK.default_context_budget(small) < PK.default_context_budget(big) and PK.default_context_budget(small, 1234) == 1234)

# ---------------- verify
v = PK.parse_verdict('```json\n{"ok": false, "issues": ["7*8 is 56 not 54"], "corrected": "7 x 8 = 56. Answer: 56"}\n```')
check("verdict parsed", v and not v["ok"] and v["issues"])
check("a plausible correction is accepted", PK.accept_correction("7 x 8 = 54. Answer: 54", v) == "7 x 8 = 56. Answer: 56")
check("refusal / huge / empty corrections are ignored",
      PK.accept_correction("a" * 100, {"ok": False, "issues": ["x"], "corrected": "I can't help with that, sorry."}) is None and PK.accept_correction("short answer text", {"ok": False, "issues": ["x"], "corrected": "z" * 900}) is None
      and PK.accept_correction("abc", {"ok": True, "issues": [], "corrected": "different"}) is None and PK.parse_verdict("garbage") is None)

# ---------------- prompt library
bi = PL.builtin()
check("25+ built-in templates, unique ids, each with a task and variables parsed", len(bi) >= 25 and len({t["id"] for t in bi}) == len(bi) and all(t["task"] in PK.TASKS for t in bi) and all(isinstance(t["vars"], list) for t in bi))
check("adult templates hidden unless adult mode is on", not any(t["category"] == "Adult studio" for t in bi) and any(t["category"] == "Adult studio" for t in PL.builtin(True)))
txt, miss = PL.render("Explain {{topic}} to {{audience|a beginner}}", {"topic": "DNS"})
check("render: value + default", txt == "Explain DNS to a beginner" and miss == [])
txt, miss = PL.render("Explain {{topic}}", {})
check("render: missing variable reported", miss == ["topic"] and "{{topic}}" in txt)
st = PL.PromptStore(Path(os.environ["JIV_DATA_DIR"]) / "p.json")
p1 = st.save("My prompt", "Do {{x}} now"); st.save("Other", "Hello", pid=None)
check("store: save/list/vars", len(st.list()) == 2 and any(p["vars"][0]["name"] == "x" for p in st.list() if p["id"] == p1["id"]))
st.save("My prompt v2", "Do {{y}}", pid=p1["id"]); st.use(p1["id"])
check("store: update in place + uses counter", len(st.list()) == 2 and next(p for p in st.list() if p["id"] == p1["id"])["title"] == "My prompt v2" and next(p for p in st.list() if p["id"] == p1["id"])["uses"] == 1)
check("store: delete + validation", st.delete(p1["id"]) and len(st.list()) == 1 and not st.delete("nope"))
try: st.save("", "x"); ok = False
except ValueError: ok = True
check("store: empty title refused", ok)

# ---------------- A/B harness with mocked models
spec = {"variants": [{"id": "plain", "user": "Extract name and deadline: {input}"},
                     {"id": "contract", "system": "Reply with ONLY one JSON object with these fields: {\"name\": string, \"deadline\": string}. No markdown, no commentary.", "user": "{input}"}],
        "cases": [{"id": "c1", "input": "Send it to Sarah by Friday.", "checks": [{"json": {"type": "object", "required": ["name", "deadline"]}}, {"max_words": 12}]},
                  {"id": "c2", "input": "Tell Sarah, due Friday.", "checks": [{"json": True}, {"contains": ["sarah"]}]}]}
r = asyncio.run(AB.run_ab(spec, {"small": AB.mock_literal, "cloud": AB.mock_chatty}))
check("A/B: structured contract beats the plain prompt on mocked models", r["winner"]["variant"] == "contract" and r["summary"]["contract"]["score"] > r["summary"]["plain"]["score"], r["summary"])
check("A/B: per-model breakdown + rows + report text", set(r["per_model"]) == {"small", "cloud"} and len(r["rows"]) == 8 and "Winner: contract" in AB.report(r), AB.report(r))
async def boom(m): raise RuntimeError("down")
r2 = asyncio.run(AB.run_ab(spec, {"x": boom}))
check("A/B: a failing model is recorded, not raised", r2["summary"]["plain"]["errors"] == 2 and r2["summary"]["plain"]["score"] == 0.0)
r3 = asyncio.run(AB.run_ab({"variants": [{"id": "a", "user": "{input}"}, {"id": "b", "user": "{input}"}], "cases": [{"id": "x", "input": "hi", "checks": []}]}, {"m": lambda m: "same"}))
check("A/B: identical variants -> tie", r3["winner"]["tie"] and r3["winner"]["variant"] is None)
check("A/B checks: mcq count, regex, forbid, starts_with", AB.run_check({"mcq": 2}, "Answer: A\nAnswer: B")[0] and AB.run_check({"regex": r"\d+"}, "n 5")[0] and not AB.run_check({"forbid": ["sorry"]}, "Sorry!")[0] and AB.run_check({"starts_with": "yes"}, "Yes, sure")[0])
check("mock models are deterministic", AB.mock_literal([{"role": "user", "content": "x"}]) == AB.mock_literal([{"role": "user", "content": "x"}]))

# ---------------- pro improver (scripted model)
class FakeStream:
    def __init__(self): self.script = []
FS = FakeStream()
async def fake_collect(base, key, model, messages, temperature=0.2, timeout=25):
    return FS.script.pop(0), None
PI.collect_chat = fake_collect
def pro(q, script, model="m"):
    FS.script = list(script); return asyncio.run(PI.pro_improve(q, base="b", key="", model=model))
o = pro("write 5 mcqs on heart failure for nclex", ['{"improved": "Write 5 NCLEX-style MCQs on heart failure: options A-D, one correct answer, and a rationale for each.", "changes": ["added format"], "questions": []}'])
check("pro improve: rewrite returned with the original beside it", o["status"] == "used" and o["original"].startswith("write 5 mcqs") and "NCLEX" in o["improved"] and o["changes"] == ["added format"], o)
o = pro("write 5 mcqs on heart failure", ['{"improved": "Write MCQs about heart failure.", "changes": []}'])
check("pro improve: a rewrite that drops a number is replaced by the structured scaffold", o["reason"] == "dropped_number" and "5" in o["improved"] and o["improved"].startswith("Task:"), o)
o = pro("explain dna", ["I'm sorry, but I can't help with that."])
check("pro improve: a model decline is surfaced and the original stays", o["status"] == "failed" and o["improved"] == "explain dna" and o["reason"] == "declined", o)
o = pro("erotic story about a 16 year old", ['{"improved": "x"}'])
check("pro improve: hard-limit request is blocked, model never called", o["status"] == "blocked" and FS.script == ['{"improved": "x"}'], o)
o = pro("write a story", ['{"improved": "Write a sex scene with Taylor Swift"}'])
check("pro improve: a rewrite that smuggles in a hard-limit is dropped", o["status"] == "blocked" and o["improved"] == "write a story", o)
o = pro("wat is dna", [], model="")
check("pro improve: offline scaffold when no model", o["status"] == "offline" and o["improved"].startswith("Task: what is dna"), o)

# ---------------- memory retrieval
dbl = D.DB(); ln = LN.Learning(dbl)
for t in ["The user's favourite database is PostgreSQL.", "The user lives in Pune.", "The user is learning Rust for embedded work.", "The user's cat is called Mochi."]: ln.add(t, "fact", "test")
got = [m["text"] for m in ln.recall("which database should I use", k=2)]
check("recall: BM25 finds the relevant memory", any("PostgreSQL" in g for g in got), got)
got = [m["text"] for m in ln.recall("how do I start", k=2, context="I want to write firmware in Rust")]
check("recall: recent conversation context pulls in a memory the question alone would miss", any("Rust" in g for g in got), got)
check("prompt_block accepts context", "Rust" in ln.prompt_block("how do I start", budget=600, context="firmware in Rust"))

# ---------------- Runner integration (scripted model)
dbx = D.DB(); ag = dbx.main_agent()
cfg = Cfg(base_url="http://127.0.0.1:11434/v1", ollama_url="http://127.0.0.1:11434", model="llama3.2:3b", max_steps=6, temperature=0.7, refusal_guard=True,
          quality_guard=True, fallback_enabled=False, prompt_improve=False, clarity_nudge=False, summarize_with_model=False, direct_writing=True)
r = A.Runner(cfg, dbx, A.Permissions(cfg, dbx))
SEEN, REPLY = [], []
def fake_stream(base, key, model, msgs, temperature=0.7, tools=None, timeout=300, extra=None):
    SEEN.append({"model": model, "msgs": msgs, "temp": temperature, "extra": extra or {}, "sys": msgs[0]["content"] if msgs[0]["role"] == "system" else ""})
    text = REPLY.pop(0) if REPLY else "ok"
    async def gen():
        yield ("text", text); yield ("done", None)
    return gen()
A.stream_chat = fake_stream
def turn(msg, reply=None, **kw):
    SEEN.clear(); REPLY[:] = list(reply or [])
    for k, v in kw.items(): cfg[k] = v
    cid = dbx.create_conv(ag["id"]); cid = cid["id"] if isinstance(cid, dict) else cid
    dbx.add_msg(cid, "user", msg, {}); evs = []
    async def emit(e): evs.append(e)
    out = asyncio.run(r.run(ag, cid, emit)); return out, evs, cid
out, evs, cid = turn("write a python function that reverses a string", ["```python\ndef r(s): return s[::-1]\n```"])
check("code request: low temperature + top_p sent to the provider", SEEN[0]["temp"] == 0.2 and SEEN[0]["extra"].get("top_p") == 0.9, SEEN[0]["temp"])
check("code request: task guide in the system prompt", "## This task (code)" in SEEN[0]["sys"] and "Style for this model" in SEEN[0]["sys"])
check("small-model system prompt stays under the 10k budget", len(SEEN[0]["sys"]) < 10000, len(SEEN[0]["sys"]))
check("tuned event + meta recorded", any(e["type"] == "tuned" and e["task"] == "code" for e in evs) and dbx.msgs(cid)[-1]["meta"]["tuned"]["family"] == "llama")
out, evs, cid = turn("write a short poem about rain", ["Rain on the roof."])
check("creative request: high temperature", SEEN[0]["temp"] >= 0.85, SEEN[0]["temp"])
out, evs, cid = turn("/short what is the capital of France", ["Paris."])
check("inline /short: directive in the system prompt, flag stripped from what the model sees, original kept in the chat",
      "brief" in SEEN[0]["sys"] and SEEN[0]["msgs"][-1]["content"] == "what is the capital of France" and dbx.msgs(cid)[0]["content"].startswith("/short"), SEEN[0]["msgs"][-1])
out, evs, cid = turn("tell me a fact", ["hi"], model="gemma3:4b")
check("Gemma: no system role reaches the server", SEEN[0]["msgs"][0]["role"] == "user" and "Jiv" in SEEN[0]["msgs"][0]["content"])
out, evs, cid = turn("tell me a fact", ["hi"], model="o3-mini", base_url="https://api.openai.com/v1")
check("OpenAI reasoning model: temperature omitted", SEEN[0]["temp"] is None and "top_p" not in {k: v for k, v in SEEN[0]["extra"].items() if v is not None}, SEEN[0])
cfg["base_url"] = "http://127.0.0.1:11434/v1"
out, evs, cid = turn("tell me a fact", ["hi"], model="qwen3:4b")
check("Qwen3: /no_think soft switch when thinking is not needed", "/no_think" in SEEN[0]["sys"], SEEN[0]["sys"][-300:])
cfg["model"] = "llama3.2:3b"
# long chat -> summary
cid = dbx.create_conv(ag["id"]); cid = cid["id"] if isinstance(cid, dict) else cid
for i in range(14):
    dbx.add_msg(cid, "user", f"topic {i}: " + "alpha " * 220, {}); dbx.add_msg(cid, "assistant", f"reply {i} " + "beta " * 220, {})
dbx.add_msg(cid, "user", "so what did we decide first?", {})
SEEN.clear(); REPLY[:] = ["We decided topic 0."]; evs = []
async def emit2(e): evs.append(e)
asyncio.run(r.run(ag, cid, emit2))
sent = SEEN[0]["msgs"]
check("long chat: older turns summarised before the model call", any("Summary of our earlier" in (m.get("content") or "") for m in sent) and PK.history_chars(sent[1:]) < 9000 and sent[-1]["content"] == "so what did we decide first?", PK.history_chars(sent))
check("long chat: notice shown + context meta saved + DB untouched", any(e["type"] == "notice" and "summarised" in e["text"] for e in evs) and dbx.msgs(cid)[-1]["meta"].get("context") and len(dbx.msgs(cid)) == 30)
cfg["summarize_history"] = False; SEEN.clear(); REPLY[:] = ["x"]; asyncio.run(r.run(ag, cid, emit2))
check("summarize_history off: the full history is sent", len(SEEN[0]["msgs"]) > 25)
cfg["summarize_history"] = True
# verify
out, evs, cid = turn("/check what is 7 times 8?", ["7 times 8 is 54, so the answer is 54 and that is final.", '{"ok": false, "issues": ["wrong product"], "corrected": "7 times 8 is 56, so the answer is 56 and that is final."}'])
check("/check: corrected answer replaces the wrong one, original kept in meta", "56" in out and dbx.msgs(cid)[-1]["meta"]["verified"]["status"] == "corrected" and "54" in dbx.msgs(cid)[-1]["meta"]["verified"]["original"] and len(SEEN) == 2, (out, SEEN and len(SEEN)))
out, evs, cid = turn("/check what is 7 times 8?", ["7 times 8 is 56, so the answer is 56 and that is final.", '{"ok": true, "issues": [], "corrected": ""}'])
check("/check: a correct answer is left alone", "56" in out and dbx.msgs(cid)[-1]["meta"]["verified"]["status"] == "ok")
out, evs, cid = turn("explain how 7 times 8 is calculated", ["56 is the answer to that, because 7 times 8 equals 56."])
check("verify off by default: exactly one model call", len(SEEN) == 1)
out, evs, cid = turn("/check write a short poem about rain", ["Rain falls softly on the roof, a gentle song of grey and green, soft."], verify_mode="off")
check("/check never applies to creative writing", len(SEEN) == 1 and "verified" not in dbx.msgs(cid)[-1]["meta"])
cfg["verify_mode"] = "off"
src = (SRC / "jiv/agent.py").read_text()
check("pk settings exist in config defaults", all(k in __import__("jiv.config", fromlist=["x"]).DEFAULTS for k in ("pk_enabled", "pk_tune", "answer_length", "plan_mode", "verify_mode", "summarize_history", "context_budget_chars", "max_tokens", "adult_mode", "adult_confirmed")))
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
