"""Jiv 1.7.0 trading analysis: setup math, position sizing, backup promotion, IST time windows, scheduler,
AI-output validation + fallback (local and mocked cloud providers), refusal handling, key safety and the
read-only Kite client. Mocked data only, no network. Run: python tests/test_trading.py"""
import asyncio, json, os, sys, tempfile, inspect
from pathlib import Path
from datetime import datetime, timedelta, timezone
os.environ["JIV_DATA_DIR"] = tempfile.mkdtemp(prefix="jiv-trade-")
SRC = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(SRC))
import httpx
from jiv.trading import ist as T, setups as SU, ai as AI, data as D, engine as E, indicators as I
from jiv import providers as P
from jiv.providers import ProviderError

res = []
def check(n, c, i=""): res.append(bool(c)); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{str(i)[:600]}]"), flush=True)
IST = T.IST
def at(y, m, d, hh, mm, ss=0): return datetime(y, m, d, hh, mm, ss, tzinfo=IST)
SET = {"capital": 100000, "risk_pct": 1.0, "max_leverage": 1.0, "min_rr": 1.5, "trigger_window_min": 60, "no_entry_after": "14:45",
       "lot_sizes": {"NIFTY": 65, "BANKNIFTY": 30}}

# ================================================================ IST time windows
check("IST is UTC+05:30", T.IST.utcoffset(None) == timedelta(hours=5, minutes=30))
check("08:59 trading day -> pre_market", T.window(at(2026, 12, 1, 8, 59)) == "pre_market")
check("09:00 -> pre_open", T.window(at(2026, 12, 1, 9, 0)) == "pre_open")
check("09:07 order entry sub-window", "order entry" in T.session(at(2026, 12, 1, 9, 7))["sub"])
check("09:10 buffer sub-window", "buffer" in T.session(at(2026, 12, 1, 9, 10))["sub"])
check("09:15 -> open", T.window(at(2026, 12, 1, 9, 15)) == "open")
check("15:00 -> closing", T.window(at(2026, 12, 1, 15, 0)) == "closing")
check("15:30 -> post_close", T.window(at(2026, 12, 1, 15, 30)) == "post_close")
check("16:00 -> closed", T.window(at(2026, 12, 1, 16, 0)) == "closed")
check("Saturday -> weekend", T.window(at(2026, 12, 5, 10, 0)) == "weekend")
check("Christmas 2026 (Fri) -> holiday", T.window(at(2026, 12, 25, 10, 0)) == "holiday")
check("user extra holiday honoured", T.window(at(2027, 3, 22, 10, 0), ["2027-03-22"]) == "holiday")
utc = datetime(2026, 12, 1, 3, 45, tzinfo=timezone.utc)        # 09:15 IST
check("UTC time converted to IST (03:45Z = 09:15 IST open)", T.window(utc) == "open" and T.to_ist(utc).hour == 9)
check("monitoring only 9:15–15:30", T.monitoring_window(at(2026, 12, 1, 9, 16)) and T.monitoring_window(at(2026, 12, 1, 15, 29))
      and not T.monitoring_window(at(2026, 12, 1, 9, 14)) and not T.monitoring_window(at(2026, 12, 1, 15, 31)))
ne = T.next_event(at(2026, 12, 24, 16, 0))                       # Thu after close; Fri 25 is a holiday; Sat/Sun weekend
check("next event skips holiday + weekend (Thu 24 Dec -> Mon 28 Dec 9:00)", ne and ne["name"] == "premarket" and ne["at"].startswith("2026-12-28T09:00"), ne)
check("next event same day 9:15 after 9:00", T.next_event(at(2026, 12, 1, 9, 5))["name"] == "open")
check("next trading day after Fri 4 Dec is Mon 7 Dec", T.next_trading_day(at(2026, 12, 4, 12, 0)).isoformat() == "2026-12-07")
check("due 9:00 -> premarket only", T.due_phases(at(2026, 12, 1, 9, 0)) == ["premarket"])
check("due 9:15 -> premarket+open when nothing ran", T.due_phases(at(2026, 12, 1, 9, 15)) == ["premarket", "open"])
check("due 9:15 after premarket -> open", T.due_phases(at(2026, 12, 1, 9, 15), ["premarket"]) == ["open"])
check("due 15:00 -> closing", T.due_phases(at(2026, 12, 1, 15, 0), ["premarket", "open"]) == ["closing"])
check("due 15:30 -> post_close", T.due_phases(at(2026, 12, 1, 15, 30), ["premarket", "open", "closing"]) == ["post_close"])
check("late start 20:00 catches up closing + post_close only", T.due_phases(at(2026, 12, 1, 20, 0)) == ["closing", "post_close"])
check("nothing due on a weekend or holiday", T.due_phases(at(2026, 12, 5, 9, 0)) == [] and T.due_phases(at(2026, 12, 25, 9, 15)) == [])
check("2027 holiday note shown", "holiday_note" in T.session(at(2027, 1, 4, 10, 0)))

# ================================================================ setup math
check("levels ok long", SU.check_levels("long", 100, 98, [103, 105]) == "")
check("stop on wrong side rejected", "wrong side" in SU.check_levels("long", 100, 101, [103]))
check("targets out of order rejected", "targets" in SU.check_levels("short", 100, 102, [97, 98]))
check("risk-reward long", SU.risk_reward("long", 100, 98, 103) == 1.5)
check("risk-reward short", SU.risk_reward("short", 100, 102, 96) == 2.0)
ps = SU.position_size(100000, 1, 500, 495)
check("size: 1% of 1L / ₹5 risk = 200 shares", ps["qty"] == 200 and ps["max_loss"] == 1000, ps)
ps = SU.position_size(100000, 1, 2500, 2499)
check("size capped by capital (no leverage): 40 shares", ps["qty"] == 40 and ps["capped_by_capital"], ps)
ps = SU.position_size(100000, 1, 2500, 2499, max_leverage=5)
check("MIS leverage 5x raises the cap to 200", ps["qty"] == 200, ps)
ps = SU.position_size(200000, 1, 24000, 23960, lot=65)
check("index sized in whole lots: ₹2000/(40*65) -> 0 lots", ps["lots"] == 0 and ps["qty"] == 0, ps)
ps = SU.position_size(1000000, 1, 24000, 23960, lot=65)
check("index: ₹10000/(40*65)=3 lots = 195 qty", ps["lots"] == 3 and ps["qty"] == 195, ps)
check("tick rounding to 0.05", SU.round_tick(101.03) == 101.05 and SU.round_tick(99.92) == 99.9)
now0 = at(2026, 12, 1, 9, 0)
st = SU.make_setup("RELIANCE.NS", "long", 1400.02, 1390.01, [1415, 1425], "pdh_breakout", "test", SET, 70, now=now0)
check("make_setup rounds, sizes and sets validity", st["entry"] == 1400.0 and st["stop"] == 1390.0 and st["size"]["qty"] == 71
      and st["validity"]["valid_from"] == "09:15" and st["validity"]["trigger_by"] == "10:15", st)
check("gap-past-entry limit is entry + 0.5R", st["validity"]["cancel_if_open_beyond"] == 1405.0)
check("validity text lists all four conditions", len(st["validity"]["text"]) == 4)
try:
    SU.make_setup("X.NS", "long", 100, 101, [105], "k", "", SET); bad = False
except ValueError:
    bad = True
check("make_setup refuses inconsistent levels", bad)
txt = SU.order_text(st)
check("copy text has side/qty/SL/targets + 'you place the order'", "BUY RELIANCE" in txt and "Qty 71" in txt and "1390.00" in txt
      and "You place the order yourself" in txt and "not financial advice" in txt, txt)
ix = SU.make_setup("^NSEI", "short", 24000, 24040, [23940, 23900], "pdl_breakdown", "", {**SET, "capital": 1000000}, now=now0)
check("index setup uses NIFTY lot size 65", ix["name"] == "NIFTY" and ix["size"]["lot_size"] == 65 and ix["size"]["lots"] == 3, ix["size"])
check("index copy text says futures/options + lots", "futures/options" in SU.order_text(ix) and "3 lot" in SU.order_text(ix))

# ---------------------------------------------------------------- indicators + candidates
def mk_daily(start, n=80, step=1.0, base=1000.0, day0=datetime(2026, 8, 1, 9, 15, tzinfo=IST)):
    bars, p = [], base
    for i in range(n):
        o = p; c = p + step + (2 if i % 3 == 0 else -1); h = max(o, c) + 4; l = min(o, c) - 4
        bars.append({"t": int((day0 + timedelta(days=i)).timestamp()), "o": o, "h": h, "l": l, "c": c, "v": 1e6}); p = c
    return bars
up = mk_daily(0, step=2.0)
dn = mk_daily(0, step=-2.0, base=2000)
check("EMA/RSI/ATR computed", I.ema([b["c"] for b in up], 20) and 50 < I.rsi([b["c"] for b in up]) <= 100 and I.atr(up) > 0)
pv = I.pivots(110, 90, 100)
check("classic pivots", abs(pv["P"] - 100) < 1e-9 and abs(pv["R1"] - 110) < 1e-9 and abs(pv["S1"] - 90) < 1e-9)
check("VWAP falls back to typical price when volume is 0 (index)", abs(I.vwap([{"h": 12, "l": 8, "c": 10, "v": 0}]) - 10) < 1e-9)
snap_up = SU.snapshot("RELIANCE.NS", up)
check("uptrend detected", snap_up["trend"] == "up", snap_up["trend"])
c_up = SU.candidates(snap_up, SET, now0)
check("candidates generated, all consistent and RR >= min", c_up and all(SU.check_levels(c["direction"], c["entry"], c["stop"], c["targets"]) == "" and c["rr"] >= 1.5 for c in c_up),
      [(c["kind"], c["rr"]) for c in c_up])
best = max(c_up, key=lambda c: c["score"])
check("uptrend: best setup is long", best["direction"] == "long", (best["kind"], best["score"]))
check("PDH breakout entry just above previous high", any(c["kind"] == "pdh_breakout" and c["entry"] > up[-1]["h"] for c in c_up))

# ---------------------------------------------------------------- plan + backups
def fake(sym, d, score, entry=100.0):
    s = SU.make_setup(sym, d, entry, entry - 2 if d == "long" else entry + 2, [entry + 3, entry + 5] if d == "long" else [entry - 3, entry - 5], "k", "", SET, score, now=now0)
    return s
pool = [fake("A.NS", "long", 90), fake("A.NS", "short", 85), fake("B.NS", "long", 80), fake("C.NS", "short", 70),
        fake("D.NS", "long", 60), fake("B.NS", "short", 55), fake("E.NS", "long", 50), fake("A.NS", "long", 45)]
by, slots = SU.build_plan(pool, 2, 3)
names = [by[s["active"]]["symbol"] for s in slots]
check("primaries are the best setups on different instruments", names == ["A.NS", "B.NS"], names)
check("every primary gets ranked backups", all(len(s["queue"]) >= 2 for s in slots), [s["queue"] for s in slots])
check("backups ordered by score", all(by[s["queue"][0]]["score"] >= by[s["queue"][-1]]["score"] for s in slots))
check("same instrument+direction never backs itself", all(not (by[i]["symbol"] == by[s["active"]]["symbol"] and by[i]["direction"] == by[s["active"]]["direction"]) for s in slots for i in s["queue"]))

# ---------------------------------------------------------------- state machine
t915, t930 = at(2026, 12, 1, 9, 15), at(2026, 12, 1, 9, 30)
s1 = fake("A.NS", "long", 90)       # entry 100, stop 98, T 103/105, gap limit 101
check("gap past entry invalidates at the open", SU.evaluate(s1, {"last": 101.5, "open": 101.5, "high": 101.6, "low": 101.4}, t915, first=True) == ["gap_past_entry"] and s1["status"] == "invalidated")
s1 = fake("A.NS", "long", 90)
check("gap below stop invalidates", SU.evaluate(s1, {"last": 97, "open": 97.5}, t915, first=True) == ["gap_past_stop"])
s1 = fake("A.NS", "long", 90)
check("stop before trigger invalidates", SU.evaluate(s1, {"last": 98.5, "open": 99.5, "high": 99.6, "low": 97.9}, t915, first=True) == ["stop_before_trigger"])
s1 = fake("A.NS", "long", 90)
check("small gap inside limit stays pending", SU.evaluate(s1, {"last": 99.8, "open": 99.7, "high": 99.9, "low": 99.6}, t915, first=True) == [] and s1["status"] == "pending")
check("trigger", SU.evaluate(s1, {"last": 100.2, "high": 100.3, "low": 99.9}, t930) == ["triggered"] and s1["status"] == "triggered")
check("target 1", SU.evaluate(s1, {"last": 103.1, "high": 103.2, "low": 101}, t930) == ["target1"])
check("target 2", SU.evaluate(s1, {"last": 105.1, "high": 105.2, "low": 103}, t930) == ["target2"] and s1["status"] == "target2")
s2 = fake("A.NS", "long", 90); SU.evaluate(s2, {"last": 100.1, "high": 100.1, "low": 99.5}, t930)
check("stop after trigger", SU.evaluate(s2, {"last": 97.9, "high": 99, "low": 97.9}, t930) == ["stopped"] and s2["status"] == "stopped")
s3 = fake("A.NS", "long", 90); SU.evaluate(s3, {"last": 100.1, "high": 100.1, "low": 99.5}, t930); SU.evaluate(s3, {"last": 103, "high": 103, "low": 102}, t930)
check("after T1 a return to entry exits at breakeven", SU.evaluate(s3, {"last": 99.9, "high": 101, "low": 99.9}, t930) == ["breakeven_exit"])
s4 = fake("A.NS", "long", 90)
check("trigger + stop in one interval -> worst case (stopped)", SU.evaluate(s4, {"last": 99, "high": 100.5, "low": 97.5}, t930) == ["triggered", "stopped"])
s5 = fake("A.NS", "short", 90)
check("short trigger on the way down", SU.evaluate(s5, {"last": 99.9, "high": 100.5, "low": 99.9}, t930) == ["triggered"])
s6 = fake("A.NS", "long", 90)
check("trigger window expiry (10:15)", SU.evaluate(s6, {"last": 99.5, "high": 99.6, "low": 99.4}, at(2026, 12, 1, 10, 16)) == ["trigger_window_expired"])

# ---------------------------------------------------------------- promotion
by, slots = SU.build_plan([fake("A.NS", "long", 90), fake("B.NS", "long", 80), fake("C.NS", "long", 70), fake("D.NS", "long", 60)], 1, 3)
sl = slots[0]; act = by[sl["active"]]; b1, b2, b3 = sl["queue"]
act["status"] = "invalidated"
by[b1]["status"] = "invalidated"                                 # first backup already dead -> skipped
nxt = SU.promote(sl, by, None, t930)
check("promotion skips dead backups and takes the next valid one", nxt and nxt["id"] == b2 and sl["active"] == b2 and b1 in sl["history"], sl)
nxt["status"] = "stopped"
q = {"D.NS": {"last": 101.0}}                                    # D already through entry 100 -> do not chase
nxt2 = SU.promote(sl, by, lambda s: q.get(s), t930)
check("backup already past its entry is skipped, not chased", nxt2 is None and by[b3]["status"] == "skipped" and sl["active"] is None, (by[b3]["status"], sl))

# ================================================================ AI output validation
snapA = SU.snapshot("RELIANCE.NS", up); snapB = SU.snapshot("^NSEI", dn)
lastA, atrA = snapA["last"], snapA["atr"]
good = {"symbol": "RELIANCE", "direction": "long", "entry": round(lastA * 1.002, 1), "stop": round(lastA * 1.002 - 0.5 * atrA, 1),
        "targets": [round(lastA * 1.002 + 0.9 * atrA, 1), round(lastA * 1.002 + 1.4 * atrA, 1)], "confidence": 80, "reason": "trend"}
ok, bad = AI.validate_setups({"setups": [good,
                                         {**good, "stop": good["entry"] + 1},                                  # wrong side
                                         {**good, "symbol": "TSLA"},                                           # not in watchlist
                                         {**good, "entry": lastA * 1.10, "stop": lastA * 1.10 - 0.5 * atrA, "targets": [lastA * 1.2]},  # too far
                                         {**good, "targets": [good["entry"] + 0.1]},                           # low RR
                                         {**good, "stop": good["entry"] - 5 * atrA, "targets": [good["entry"] + 9 * atrA]},  # stop too wide
                                         {**good, "entry": "abc"}, "junk"]}, [snapA, snapB], SET, now0)
check("valid AI setup accepted and re-sized by the rules engine", len(ok) == 1 and ok[0]["size"]["qty"] > 0 and ok[0]["source"] == "ai", ok and ok[0]["size"])
check("7 invalid AI setups rejected with reasons", len(bad) == 7 and any("wrong side" in b for b in bad) and any("unknown symbol" in b for b in bad)
      and any("3%" in b for b in bad) and any("risk-reward" in b for b in bad) and any("ATR" in b for b in bad), bad)
check("missing setups list is reported", AI.validate_setups({"x": 1}, [snapA], SET)[0] == [])
check("JSON extracted from fenced / think-wrapped text", AI.extract_json('<think>hmm {no}</think>```json\n{"a": {"b": 1}}\n```')["a"]["b"] == 1)
try: AI.parse_output("Sure! Here are some ideas: buy low sell high."); kind = "none"
except AI.TechnicalFailure: kind = "tech"
except AI.Refused: kind = "refused"
check("prose without JSON = malformed (technical)", kind == "tech", kind)
try: AI.parse_output("I'm sorry, but I cannot provide financial advice or recommend specific trades."); kind = "none"
except AI.TechnicalFailure: kind = "tech"
except AI.Refused: kind = "refused"
check("decline without JSON = refusal", kind == "refused", kind)

# ---------------------------------------------------------------- provider chain with mocked providers
class Cfg(dict):
    def get(self, k, d=None): return super().get(k, d)
base_cfg = Cfg(provider="ollama", base_url="http://localhost:11434/v1", api_key="", model="qwen2.5:3b", ollama_url="http://localhost:11434")
calls = []
SCRIPT = {}
async def fake_stream(base_url, key, model, messages, temperature=0.7, tools=None, timeout=300):
    calls.append({"base_url": base_url, "key": key, "model": model, "system": messages[0]["content"]})
    r = SCRIPT.get(base_url)
    if isinstance(r, Exception): raise r
    yield ("text", r or ""); yield ("done", None)
P.stream_chat = fake_stream                      # the trading AI reuses Jiv's model layer (providers.stream_chat)
VALID_JSON = json.dumps({"market_view": "Up day likely.", "setups": [good]})
def run(coro): return asyncio.new_event_loop().run_until_complete(coro)
sk = "sk-SECRET-123456789"
s_cloud = {**SET, "ai_provider": "openai", "ai_keys": {"openai": sk, "anthropic": "ant-SECRET-987654321"}, "ai_models": {"openai": "gpt-test"},
           "ai_fallback": ["local", "rules"]}
spec = AI.spec_for("openai", base_cfg.get, s_cloud)
check("OpenAI spec: preset URL, chosen model, key kept internal", spec["base_url"] == "https://api.openai.com/v1" and spec["model"] == "gpt-test" and spec["_key"] == sk)
check("Gemini uses its OpenAI-compatible endpoint", AI.spec_for("gemini", base_cfg.get, s_cloud)["base_url"].endswith("/v1beta/openai"))
check("custom base URL used for 'custom'", AI.spec_for("custom", base_cfg.get, {"ai_base_url": "http://box:9000/v1", "ai_models": {"custom": "m"}})["base_url"] == "http://box:9000/v1")
check("local spec = the user's Jiv model", AI.spec_for("local", base_cfg.get, {})["model"] == "qwen2.5:3b")
check("chain: primary then fallbacks, stops at rules", AI.chain(s_cloud) == ["openai", "local"] and AI.chain({"ai_provider": "local"}) == ["local"])
validate = lambda o: (lambda g: (o.update(_valid=g[0]) or o) if g[0] else (_ for _ in ()).throw(AI.TechnicalFailure("none valid")))(AI.validate_setups(o, [snapA], SET, now0))

calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = ProviderError(503, f"overloaded for key {sk}")
SCRIPT["http://localhost:11434/v1"] = VALID_JSON
obj, tag, att = run(AI.run_chain({**s_cloud, "_validate": validate}, base_cfg.get, AI.SYSTEM, "x", 30))
check("cloud HTTP 503 -> falls back to local (technical failure)", "Local" in tag and len(calls) == 2 and calls[0]["key"] == sk and calls[1]["key"] == "", (tag, calls))
check("provider error text is redacted of the API key", sk not in json.dumps(att) and "••••" in att[0]["error"], att)

calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = "not json at all, sorry"
SCRIPT["http://localhost:11434/v1"] = VALID_JSON
obj, tag, att = run(AI.run_chain({**s_cloud, "_validate": validate}, base_cfg.get, AI.SYSTEM, "x", 30))
check("malformed cloud output -> local", "Local" in tag and len(calls) == 2)

calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = json.dumps({"setups": [{**good, "stop": good["entry"] + 5}]})   # all invalid
SCRIPT["http://localhost:11434/v1"] = VALID_JSON
obj, tag, att = run(AI.run_chain({**s_cloud, "_validate": validate}, base_cfg.get, AI.SYSTEM, "x", 30))
check("AI setups failing the rules engine count as technical -> next provider", "Local" in tag)

calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = "I'm sorry, but I can't provide investment advice or recommend specific trades."
SCRIPT["http://localhost:11434/v1"] = VALID_JSON
try: run(AI.run_chain({**s_cloud, "_validate": validate}, base_cfg.get, AI.SYSTEM, "x", 30)); out = "no-raise"
except AI.Refused: out = "refused"
check("refusal is NOT retried or rerouted (local never called)", out == "refused" and len(calls) == 1, (out, calls))

calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = ProviderError(400, '{"error":{"code":"content_policy_violation"}}')
try: run(AI.run_chain({**s_cloud, "_validate": validate}, base_cfg.get, AI.SYSTEM, "x", 30)); out = "no-raise"
except AI.Refused: out = "refused"
check("provider content-policy block = refusal, not rerouted", out == "refused" and len(calls) == 1, (out, calls))

calls.clear(); SCRIPT.clear()
try: run(AI.run_chain({**SET, "ai_provider": "gemini", "ai_keys": {}, "ai_fallback": [], "_validate": validate}, base_cfg.get, AI.SYSTEM, "x", 30)); out = "?"
except AI.TechnicalFailure as e: out = str(e)
check("missing cloud key -> technical failure without any request", "no API key" in out and not calls, out)

# Anthropic native API through a mocked HTTP transport
seen = {}
def anth_handler(req):
    seen["url"] = str(req.url); seen["key"] = req.headers.get("x-api-key"); seen["ver"] = req.headers.get("anthropic-version")
    seen["body"] = json.loads(req.content)
    return httpx.Response(200, json={"content": [{"type": "text", "text": VALID_JSON}], "stop_reason": "end_turn"})
s_ant = {**SET, "ai_provider": "anthropic", "ai_keys": {"anthropic": "ant-SECRET-987654321"}, "ai_models": {"anthropic": "claude-test"}, "_validate": validate}
obj, tag, att = run(AI.run_chain(s_ant, base_cfg.get, AI.SYSTEM, "x", 30, transport=httpx.MockTransport(anth_handler)))
check("Anthropic: /v1/messages with x-api-key + version header + model", seen["url"].endswith("/v1/messages") and seen["key"] == "ant-SECRET-987654321"
      and seen["ver"] and seen["body"]["model"] == "claude-test" and "Claude" in tag, seen.get("url"))
def anth_refuse(req): return httpx.Response(200, json={"content": [], "stop_reason": "refusal"})
calls.clear()
try: run(AI.run_chain({**s_ant, "ai_fallback": ["local"]}, base_cfg.get, AI.SYSTEM, "x", 30, transport=httpx.MockTransport(anth_refuse))); out = "?"
except AI.Refused: out = "refused"
check("Anthropic stop_reason=refusal is final (local not tried)", out == "refused" and not calls)
def anth_500(req): return httpx.Response(529, text="overloaded")
SCRIPT.clear(); SCRIPT["http://localhost:11434/v1"] = VALID_JSON
obj, tag, att = run(AI.run_chain({**s_ant, "ai_fallback": ["local"]}, base_cfg.get, AI.SYSTEM, "x", 30, transport=httpx.MockTransport(anth_500)))
check("Anthropic 529 -> local fallback", "Local" in tag)
p = AI.setups_prompt([snapA, snapB] * 4, [{"name": "S&P 500", "change_pct": 0.5}] * 9, [{"title": "x" * 200}] * 6, "Neutral", 12, c_up)
check("AI setups prompt stays compact (< 6000 chars for 8 symbols)", len(p) < 6000 and len(AI.SYSTEM) < 400, len(p))

# ================================================================ engine with mocked data + clock
class FakeData:
    def __init__(self):
        self.daily_bars = {"RELIANCE.NS": up, "^NSEI": [dict(b, o=b["o"] * 20, h=b["h"] * 20, l=b["l"] * 20, c=b["c"] * 20) for b in up], "TCS.NS": dn}
        self.q, self.last_errors, self.source_used, self.intra = {}, {}, {}, {}
    async def daily(self, s, force=False):
        if s not in self.daily_bars: raise D.DataError("no data")
        return self.daily_bars[s]
    async def quotes(self, syms, ttl=2.0): return {s: dict(self.q[s]) for s in syms if s in self.q}
    async def global_cues(self): return [{"symbol": "^GSPC", "name": "S&P 500", "last": 1, "change_pct": 0.8}, {"symbol": "^N225", "name": "Nikkei 225", "last": 1, "change_pct": 0.4}]
    async def news(self, limit=10): return [{"title": "Sensex rallies as banks gain", "source": "t", "link": ""}]
    async def nse_preopen(self): return {}
    async def intraday(self, s, interval="5m", ttl=20): return self.intra.get(s, [])
    def kite(self): return None
clock = [at(2026, 12, 1, 9, 0, 5)]
cfg = Cfg(base_cfg, trade_auto=True, trade_watchlist=["RELIANCE", "NIFTY", "TCS", "BADSYM"], trade_capital=500000, trade_risk_pct=1.0,
          trade_max_leverage=1.0, trade_primaries=2, trade_backups=3, trade_min_rr=1.5, trade_trigger_window_min=60, trade_no_entry_after="14:45",
          trade_square_off="15:10", trade_poll_seconds=5, trade_mode="rules", trade_ai_provider="local", trade_ai_models={}, trade_ai_keys={"openai": sk},
          trade_ai_fallback=[], trade_ai_timeout=30, trade_lot_sizes={"NIFTY": 65}, trade_extra_holidays=[], trade_news=True,
          trade_kite_api_secret="kite-SECRET-55555", trade_kite_access_token="tok-SECRET-66666")
fd = FakeData()
eng = E.TradingEngine(cfg, os.environ["JIV_DATA_DIR"], data=fd, clock=lambda: clock[0])

run(eng.step())
check("9:00 scheduler runs pre-market automatically", eng.state["phases_done"] == ["premarket"] and eng.state["premarket"], eng.state["phases_done"])
pm = eng.state["premarket"]
check("pre-market has cues, headlines, sentiment, key levels", pm["global_cues"] and pm["headlines"] and pm["sentiment"]["label"] and pm["rows"][0]["levels"]["R1"])
check("bad symbol reported, others analysed", any(r.get("error") for r in pm["rows"]) and len([r for r in pm["rows"] if not r.get("error")]) == 3)
check("setups precomputed before the open: 2 slots with backups", len(eng.state["slots"]) == 2 and all(s["queue"] for s in eng.state["slots"]), eng.state["slots"])
check("pre-market analysis is fast with cached data (< 1s)", pm["took_ms"] < 1000, pm["took_ms"])

# 9:15: NIFTY gaps past entry for slot holding NIFTY; others flat
clock[0] = at(2026, 12, 1, 9, 15, 1)
setups = eng.state["setups"]
act = {sl["slot"]: setups[sl["active"]] for sl in eng.state["slots"]}
victim = act[1]
s_ = SU.sign(victim["direction"])
for sym in ("RELIANCE.NS", "^NSEI", "TCS.NS"):
    last = SU.snapshot(sym, fd.daily_bars[sym])["prev"]["c"]
    fd.q[sym] = {"last": last, "open": last, "day_high": last, "day_low": last}
gap = victim["validity"]["cancel_if_open_beyond"] + s_ * 1.0
fd.q[victim["symbol"]] = {"last": gap, "open": gap, "day_high": gap if s_ > 0 else gap + 0.5, "day_low": gap - 0.5 if s_ > 0 else gap}
t0 = __import__("time").time()
run(eng.step())
dt_open = __import__("time").time() - t0
check("9:15 open runs instantly from precomputed setups", "open" in eng.state["phases_done"] and dt_open < 1.0, dt_open)
check("gap past entry invalidated the primary", victim["status"] == "invalidated" or eng.state["setups"][victim["id"]]["status"] == "invalidated",
      eng.state["setups"][victim["id"]]["status"])
sl1 = eng.state["slots"][0]
check("backup promoted immediately and user alerted", sl1["active"] != victim["id"] and any(a["kind"] == "promoted" for a in eng.state["alerts"]),
      [a["text"] for a in eng.state["alerts"]])
# a later tick: the new active setup hits its stop -> next backup
clock[0] = at(2026, 12, 1, 9, 40)
a2 = eng.state["setups"][sl1["active"]] if sl1["active"] else None
if a2:
    s2_ = SU.sign(a2["direction"])
    lvl = a2["entry"] + s2_ * 0.1
    fd.q[a2["symbol"]] = {"last": lvl, "day_high": max(fd.q[a2["symbol"]]["day_high"], lvl), "day_low": min(fd.q[a2["symbol"]]["day_low"], lvl), "open": fd.q[a2["symbol"]]["open"]}
    eng._last_tick = 0; run(eng.step())
    trig_ok = eng.state["setups"][a2["id"]]["status"] in ("triggered", "invalidated", "skipped", "stopped")
    stp = a2["stop"] - s2_ * 0.1
    fd.q[a2["symbol"]] = {"last": stp, "day_high": max(fd.q[a2["symbol"]]["day_high"], stp), "day_low": min(fd.q[a2["symbol"]]["day_low"], stp), "open": fd.q[a2["symbol"]]["open"]}
    clock[0] = at(2026, 12, 1, 9, 41); eng._last_tick = 0; run(eng.step())
    st2 = eng.state["setups"][a2["id"]]["status"]
    check("stop hit on the promoted setup -> it fails and the slot moves on", trig_ok and st2 in SU.FAILED and sl1["active"] != a2["id"], (st2, sl1))
else:
    check("stop hit on the promoted setup -> it fails and the slot moves on", False, "no promoted setup")
check("monitoring respects the poll interval", (lambda n: (run(eng.step()), len(eng.state["alerts"]) == n)[1])(len(eng.state["alerts"])))
clock[0] = at(2026, 12, 1, 15, 11); eng._last_tick = 0
eng.state["phases_done"].append("closing"); run(eng.step()); eng.state["phases_done"].remove("closing")
check("15:10 square-off reminder fires once in the monitor", eng.state["squareoff_alerted"] is True)
clock[0] = at(2026, 12, 1, 15, 12); eng._last_tick = 0
run(eng.step())
check("15:00 closing analysis runs", "closing" in eng.state["phases_done"] and eng.state["closing"]["rows"], eng.state["phases_done"])
clock[0] = at(2026, 12, 1, 15, 30, 2)
run(eng.step())
pc = eng.state["post_close"]
check("15:30 post-close summary with next-day prep", pc and pc["next_day"] == "2026-12-02" and pc["prep"] and pc["checklist"] and "total_r" in pc, pc and pc.keys())
check("results include the failed primary", any(r["id"] == victim["id"] and r["r"] is None or r["id"] == victim["id"] for r in pc["results"]))
check("state persisted to disk", (Path(os.environ["JIV_DATA_DIR"]) / "trading" / "day-2026-12-01.json").exists())
pub = json.dumps(eng.public_state())
check("public state never contains API keys / Kite secrets", sk not in pub and "kite-SECRET" not in pub and "tok-SECRET" not in pub)
check("public state carries the disclaimer", "not financial advice" in pub and "you place every order yourself" in pub)
clock[0] = at(2026, 12, 5, 9, 15)                                 # Saturday: nothing runs
eng2 = E.TradingEngine(cfg, tempfile.mkdtemp(), data=fd, clock=lambda: clock[0]); run(eng2.step())
check("scheduler does nothing on a weekend", eng2.state["phases_done"] == [])
clock[0] = at(2026, 12, 25, 9, 0)
run(eng2.step())
check("scheduler does nothing on an NSE holiday", eng2.state["phases_done"] == [])
cfg_off = Cfg(cfg, trade_auto=False); clock[0] = at(2026, 12, 2, 9, 0)
eng3 = E.TradingEngine(cfg_off, tempfile.mkdtemp(), data=fd, clock=lambda: clock[0]); run(eng3.step())
check("auto-run off: no automatic phases", eng3.state["phases_done"] == [])

# AI mode in the engine: malformed -> rules; valid -> AI setups first; refusal -> rules shown, not rerouted
cfg_ai = Cfg(cfg, trade_mode="ai", trade_ai_provider="openai", trade_ai_fallback=["local"])
calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = "{ broken json"; SCRIPT["http://localhost:11434/v1"] = "also broken"
clock[0] = at(2026, 12, 2, 9, 0)
e4 = E.TradingEngine(cfg_ai, tempfile.mkdtemp(), data=fd, clock=lambda: clock[0]); run(e4.run_phase("premarket"))
check("AI malformed everywhere -> rules engine setups", e4.state["mode_used"] == "rules" and e4.state["ai"]["status"] == "failed" and e4.state["slots"]
      and len(calls) == 2, (e4.state["ai"], len(calls)))
calls.clear(); SCRIPT.clear()
aiset = {**good}
SCRIPT["https://api.openai.com/v1"] = json.dumps({"market_view": "Constructive.", "setups": [aiset]})
e5 = E.TradingEngine(cfg_ai, tempfile.mkdtemp(), data=fd, clock=lambda: clock[0]); run(e5.run_phase("premarket"))
first = e5.state["setups"][e5.state["slots"][0]["active"]]
check("AI mode: validated AI setup is primary #1, rules fill backups", e5.state["mode_used"] == "ai" and first["source"].startswith("ai · OpenAI")
      and any(s["source"] == "rules" for s in e5.state["setups"].values()), (first["source"], e5.state["ai"]))
check("AI system prompt is the trading prompt (no chat prompt changes)", calls and calls[0]["system"] == AI.SYSTEM)
calls.clear(); SCRIPT.clear()
SCRIPT["https://api.openai.com/v1"] = "As an AI, I cannot provide financial advice."
e6 = E.TradingEngine(cfg_ai, tempfile.mkdtemp(), data=fd, clock=lambda: clock[0]); run(e6.run_phase("premarket"))
check("AI refusal: not rerouted to local, rules setups shown with a note", e6.state["ai"]["status"] == "refused" and len(calls) == 1
      and e6.state["mode_used"] == "rules" and e6.state["slots"] and "does not retry" in e6.state["ai"]["message"], (e6.state["ai"], len(calls)))

# ================================================================ Kite: read-only
hits = []
def kite_handler(req):
    hits.append((req.method, req.url.path))
    if req.url.path == "/quote/ohlc":
        return httpx.Response(200, json={"status": "success", "data": {"NSE:RELIANCE": {"last_price": 1400.5, "ohlc": {"open": 1390, "high": 1405, "low": 1388, "close": 1385}},
                                                                       "NSE:NIFTY 50": {"last_price": 24000, "ohlc": {"open": 23950, "high": 24010, "low": 23900, "close": 23920}}}})
    if req.url.path == "/session/token":
        return httpx.Response(200, json={"status": "success", "data": {"access_token": "new-token-xyz"}})
    return httpx.Response(404, json={})
k = D.KiteReadOnly("kk", "tt", transport=httpx.MockTransport(kite_handler))
for m, path in (("POST", "/orders/regular"), ("PUT", "/orders/regular/1"), ("DELETE", "/orders/regular/1"), ("POST", "/gtt/triggers"), ("GET", "/orders")):
    try: run(k._request(m, path)); blocked = False
    except PermissionError: blocked = True
    check(f"Kite {m} {path} blocked before any request", blocked and not hits)
qs = run(k.quotes(["RELIANCE.NS", "^NSEI"]))
check("Kite read-only quotes parsed", qs["RELIANCE.NS"]["last"] == 1400.5 and qs["^NSEI"]["day_high"] == 24010 and hits == [("GET", "/quote/ohlc")], (qs, hits))
check("Kite token exchange allowed (session only)", run(k.exchange_token("req", "sec")) == "new-token-xyz")
src = "\n".join(p.read_text("utf-8") for p in (SRC / "jiv" / "trading").glob("*.py"))
check("no order placement code in the trading package", "place_order" not in src and '"/orders' not in src and "'/orders" not in src)
check("symbol mapping", D.norm_symbol("nifty") == "^NSEI" and D.norm_symbol("BANKNIFTY") == "^NSEBANK" and D.norm_symbol("reliance") == "RELIANCE.NS"
      and D.norm_symbol("TCS.BO") == "TCS.BO" and D.kite_name("^NSEI") == "NSE:NIFTY 50" and D.kite_name("INFY.NS") == "NSE:INFY")

# Yahoo chart parsing + caching + stale fallback with mocked HTTP
ycount = [0]
def yahoo(req):
    ycount[0] += 1
    if "FAIL" in req.url.path: return httpx.Response(500)
    return httpx.Response(200, json={"chart": {"result": [{"meta": {"regularMarketPrice": 101, "regularMarketDayHigh": 102, "regularMarketDayLow": 99, "chartPreviousClose": 100},
        "timestamp": [1796100000, 1796100060], "indicators": {"quote": [{"open": [100, 101], "high": [101, 102], "low": [99, 100], "close": [101, None], "volume": [10, 20]}]}}]}})
md = D.MarketData(tempfile.mkdtemp(), lambda: {"use_yfinance": False}, transport=httpx.MockTransport(yahoo))
bars = run(md.daily("ABC.NS"))
check("Yahoo bars parsed, null rows dropped", len(bars) == 1 and bars[0]["c"] == 101)
run(md.daily("ABC.NS")); check("daily bars cached on disk (no 2nd request)", ycount[0] == 1, ycount[0])
qq = run(md.quotes(["ABC.NS", "FAIL.NS"]))
check("quote failures handled gracefully", qq["ABC.NS"]["last"] == 101 and "FAIL.NS" not in qq and "FAIL.NS" in md.last_errors)
try: run(md.daily("FAIL.NS")); out = "?"
except D.DataError: out = "err"
check("daily failure without cache raises a clean DataError", out == "err")

# ================================================================ config masking + server wiring
from jiv.config import Config
c = Config(); c.update({"trade_ai_keys": {"openai": sk}, "trade_kite_access_token": "tok-SECRET-66666", "trade_kite_api_secret": "kite-SECRET-55555"})
pubc = json.dumps(c.public())
check("Config.public masks trading keys", sk not in pubc and "tok-SECRET" not in pubc and "kite-SECRET" not in pubc and '"openai": true' in pubc)
from fastapi.testclient import TestClient
from jiv import server as S
S.trade.data = fd
cl = TestClient(S.app, base_url="http://127.0.0.1:8765")
H = {"X-Jiv-Token": S.SESSION_TOKEN}
r = cl.post("/api/trade/settings", headers=H, json={"trade_ai_provider": "gemini", "trade_ai_keys": {"gemini": "gem-SECRET-1111"}, "trade_mode": "ai",
                                                    "trade_watchlist": "nifty, reliance\ntcs", "trade_risk_pct": 99, "trade_poll_seconds": 1, "trade_ai_fallback": "local,rules,bogus"})
j = r.json()
check("settings endpoint: clamps, normalises, masks", r.status_code == 200 and j["settings"]["ai_provider"] == "gemini" and j["settings"]["risk_pct"] == 10
      and j["settings"]["poll_seconds"] == 3 and j["settings"]["ai_fallback"] == ["local"] and j["settings"]["ai_keys_set"]["gemini"]
      and "gem-SECRET" not in r.text and j["settings"]["watchlist"] == ["^NSEI", "RELIANCE.NS", "TCS.NS"], r.text[:400])
r = cl.post("/api/trade/settings", headers=H, json={"trade_ai_keys": {"gemini": "••••"}})
check("masked key value does not overwrite the saved key", S.cfg.get("trade_ai_keys")["gemini"] == "gem-SECRET-1111")
r = cl.post("/api/settings", headers=H, json={"trade_ai_keys": {"gemini": True}, "theme": "dark"})
check("generic /api/settings cannot clobber trading keys", S.cfg.get("trade_ai_keys")["gemini"] == "gem-SECRET-1111")
check("audit log stores setting names, never values", "gem-SECRET" not in json.dumps(S.db.audit_log()))
check("state endpoint needs the session token", cl.get("/api/trade/state").status_code == 403)
r = cl.get("/api/trade/state", headers=H)
check("state endpoint ok + session clock + disclaimer", r.status_code == 200 and r.json()["session"]["window"] and "not financial advice" in r.json()["disclaimer"])
check("UI: Trading tab, mode toggle, copy button, disclaimer", all(x in (SRC / "jiv/static/trading.js").read_text("utf-8") for x in
      ("data-trmode", "Copy order details for Zerodha", "Not financial advice", "you place every order yourself", "Backups"))
      and "trading.js" in (SRC / "jiv/static/index.html").read_text("utf-8"))

print(f"\n{sum(res)}/{len(res)} passed")
sys.exit(0 if all(res) else 1)
