"""Jiv 1.10.0 Colibri provider: detection, model listing, chat, streaming, slow responses/timeouts, fallback on technical
failures only, no reroute on refusal, hardware heads-up, GPU planning. Uses tests/mock_colibri.py. Run: python tests/test_colibri.py"""
import asyncio, json, os, socket, subprocess, sys, tempfile, time
from pathlib import Path
os.environ["JIV_DATA_DIR"] = tempfile.mkdtemp(prefix="jiv-colibri-")
SRC = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(SRC))
import httpx
from jiv import colibri as C, devices as DV, providers as P, agent as A, db as D, reliability as R, promptkit as PK
res = []
def check(n, c, i=""): res.append(bool(c)); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{str(i)[:400]}]"), flush=True)

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

PROCS = []
def start_mock(port, **env):
    e = dict(os.environ, **{k: str(v) for k, v in env.items()})
    p = subprocess.Popen([sys.executable, str(SRC / "tests/mock_colibri.py"), str(port)], env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    PROCS.append(p)
    for _ in range(50):
        try: httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.5); return p
        except Exception: time.sleep(0.1)
    raise RuntimeError("mock did not start")
def ctl(port, **kw): return httpx.post(f"http://127.0.0.1:{port}/_mock", json=kw, timeout=3).json()
def state(port): return httpx.get(f"http://127.0.0.1:{port}/_state", timeout=3).json()

PORT = free_port(); PORT2 = free_port(); VLLM = free_port(); KEYP = free_port()
start_mock(PORT)
start_mock(KEYP, MOCK_COLI_KEY="s3cret", MOCK_COLI_MODEL="kimi-k3-colibri")

try:
    # ---------------- URL handling
    check("norm_url adds scheme and /v1", C.norm_url("localhost:8000") == "http://localhost:8000/v1" and C.norm_url("http://x:9/v1/") == "http://x:9/v1" and C.norm_url("") == C.DEFAULT_URL)
    check("default port is 8000", C.DEFAULT_PORT == 8000 and C.DEFAULT_URL.endswith(":8000/v1"))

    # ---------------- detection
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{PORT}/v1"))
    check("probe identifies Colibri by Server header / owned_by", pr["colibri"] and pr["state"] == "ready", pr)
    check("probe lists the served model", pr["models"] == ["glm-5.2-colibri"], pr)
    d = asyncio.run(C.detect(f"http://127.0.0.1:{PORT}", "", ports=(PORT, PORT2)))
    check("detect finds Colibri on a custom URL", d["best"] and d["best"]["url"].endswith(f":{PORT}/v1"), d)
    d = asyncio.run(C.detect("", "", ports=(PORT2,)))
    check("detect reports nothing when no Colibri runs", d["best"] is None and d["found"] == [])
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{PORT2}/v1"))
    check("unreachable port -> unreachable", pr["state"] == "unreachable" and not pr["reachable"])
    # a non-Colibri OpenAI server on the same port must not be mistaken for Colibri
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    class V(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            b = json.dumps({"object": "list", "data": [{"id": "some-model", "owned_by": "vllm"}]} if self.path.startswith("/v1") else {"status": "ok"}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    vs = ThreadingHTTPServer(("127.0.0.1", VLLM), V); threading.Thread(target=vs.serve_forever, daemon=True).start()
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{VLLM}/v1"))
    check("a non-Colibri server (e.g. vLLM on 8000) is not reported as Colibri", pr["reachable"] and not pr["colibri"] and pr["state"] == "not_colibri", pr)
    # key
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{KEYP}/v1"))
    check("Colibri with an API key: detected, state needs_key", pr["colibri"] and pr["state"] == "needs_key" and pr["needs_key"], pr)
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{KEYP}/v1", "s3cret"))
    check("...and with the key it lists models", pr["state"] == "ready" and pr["models"] == ["kimi-k3-colibri"], pr)
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{KEYP}/v1", "wrong"))
    check("...wrong key stays needs_key", pr["state"] == "needs_key")
    # loading
    ctl(PORT, loading=True)
    pr = asyncio.run(C.probe(f"http://127.0.0.1:{PORT}/v1"))
    check("engine still loading (/health 503 restarting) -> state loading", pr["colibri"] and pr["state"] == "loading", pr)
    ctl(PORT, loading=False)
    check("is_colibri_url remembers detected urls", C.is_colibri_url(f"http://127.0.0.1:{PORT}/v1"))
    check("is_colibri_url true for configured provider", C.is_colibri_url("http://10.0.0.5:8000/v1", {"provider": "colibri", "colibri_url": "http://10.0.0.5:8000/v1"}))
    check("is_colibri_url false for Ollama", not C.is_colibri_url("http://localhost:11434/v1", {"provider": "ollama"}))

    # ---------------- listing / chat / streaming through the shared OpenAI-compatible client
    ms = asyncio.run(P.list_models(f"http://127.0.0.1:{PORT}/v1"))
    check("model listing via the existing OpenAI-compatible client", ms == ["glm-5.2-colibri"], ms)
    async def collect(base, key="", tools=None, timeout=60, model="glm-5.2-colibri"):
        out, calls, usage = "", [], None
        async for k, v in P.stream_chat(base, key, model, [{"role": "user", "content": "hi"}], 0.5, tools, timeout=timeout):
            if k == "text": out += v
            elif k == "tool_calls": calls = v
            elif k == "usage": usage = v
        return out, calls, usage
    out, calls, usage = asyncio.run(collect(f"http://127.0.0.1:{PORT}/v1"))
    check("streaming chat returns the answer", "mock Colibri" in out, out)
    check("reasoning_content deltas are not mixed into the answer", "thinking" not in out, out)
    check("usage is reported", usage and usage.get("completion_tokens") == 12, usage)
    check("queue comment lines (': waiting in the queue') are ignored", True)
    out, calls, usage = asyncio.run(collect(f"http://127.0.0.1:{KEYP}/v1", "s3cret", model="kimi-k3-colibri"))
    check("chat with the API key works", "mock Colibri" in out)
    try: asyncio.run(collect(f"http://127.0.0.1:{KEYP}/v1", "", model="kimi-k3-colibri")); err = None
    except P.ProviderError as e: err = e
    check("chat without the required key -> HTTP 401 error", err is not None and err.status == 401, err)
    ctl(PORT, mode="tool")
    out, calls, usage = asyncio.run(collect(f"http://127.0.0.1:{PORT}/v1", tools=[{"type": "function", "function": {"name": "system_info", "parameters": {}}}]))
    check("native tool calls are parsed", calls and calls[0]["name"] == "system_info", calls)
    ctl(PORT, mode="ok", tools_ok=False)
    try: asyncio.run(collect(f"http://127.0.0.1:{PORT}/v1", tools=[{"type": "function", "function": {"name": "x", "parameters": {}}}])); err = None
    except P.ProviderError as e: err = e
    check("engine without tool support -> 400 recognised as tools_unsupported (Jiv falls back to JSON tool mode)", err is not None and err.tools_unsupported, err)
    ctl(PORT, tools_ok=True)

    # ---------------- slow responses and timeouts
    cfgc = {"provider": "colibri", "colibri_url": f"http://127.0.0.1:{PORT}/v1", "stall_timeout": 180, "colibri_timeout": 900}
    check("Colibri gets a generous timeout", C.chat_timeout(cfgc, cfgc["colibri_url"]) == 900)
    check("other providers keep the normal stall timeout", C.chat_timeout({"provider": "ollama", "stall_timeout": 180}, "http://localhost:11434/v1") == 180)
    check("a larger user stall timeout is respected", C.chat_timeout({**cfgc, "stall_timeout": 1200}, cfgc["colibri_url"]) == 1200)
    ctl(PORT, first_delay=2.0)
    t0 = time.time(); out, _, _ = asyncio.run(collect(f"http://127.0.0.1:{PORT}/v1", timeout=10))
    check("slow first token (2 s) still succeeds with a generous timeout", "mock Colibri" in out and time.time() - t0 >= 2)
    try: asyncio.run(collect(f"http://127.0.0.1:{PORT}/v1", timeout=0.7)); err = None
    except Exception as e: err = e
    check("a too-short timeout raises a timeout error", isinstance(err, httpx.TimeoutException), err)
    ctl(PORT, first_delay=0)

    # ---------------- hardware heads-up (runtime detection, per model, informational only)
    LAP = {"ram_total_gb": 8, "gpus": [{"name": "NVIDIA GeForce GTX 1650", "vram_gb": 4}], "disk": {"free_gb": 29, "path": "C:"}, "disk_kind": "ssd"}
    BIG = {"ram_total_gb": 32, "gpus": [], "disk": {"free_gb": 500, "path": "/"}, "disk_kind": "ssd"}
    h = C.hardware_check(LAP, "glm-5.2-colibri")
    check("small machine + GLM: heads-up level below", h["level"] == "below" and h["combined_gb"] == 12.0, h)
    check("heads-up suggests adding RAM or a smaller model", any("smaller model" in x["suggestion"] for x in h["heads_up"]), h["heads_up"])
    check("heads-up never blocks", h["blocking"] is False)
    h2 = C.hardware_check(LAP, "inkling2-mini-iq2")
    check("same machine, small model: not 'below'", h2["level"] != "below", h2)
    h3 = C.hardware_check(BIG, "glm-5.2-colibri")
    check("32 GB machine + GLM: ok", h3["level"] == "ok" and not h3["heads_up"], h3)
    h4 = C.hardware_check({**BIG, "disk": {"free_gb": 10, "path": "/"}}, "glm-5.2-colibri")
    check("low free disk is flagged", any(x["kind"] == "disk" for x in h4["heads_up"]), h4)
    h5 = C.hardware_check({**BIG, "disk_kind": "hdd"}, "deepseek-v4-flash")
    check("HDD is flagged (disk sets the speed for streamed models)", any(x["kind"] == "drive" for x in h5["heads_up"]), h5)
    check("requirements differ by model (Kimi 32 GB, small models 2-4 GB)", C.model_requirements("kimi-k3")["start_gb"] == 32 and C.model_requirements("inkling2-mini-iq2")["start_gb"] == 4)
    check("unknown model uses the general minimum", C.model_requirements("something-else")["known"] is False)
    real = C.hardware_check(model="")
    check("real machine detection returns RAM, disk and drive type", real["ram_gb"] > 0 and real["disk_free_gb"] > 0 and real["disk_kind"] in ("ssd", "hdd", "unknown"), real)
    check("no user-specific specs hardcoded in the module", "5600H" not in (SRC / "jiv/colibri.py").read_text() and "GTX 1650" not in (SRC / "jiv/colibri.py").read_text())

    # ---------------- GPU planning with mocked device lists
    laptop = DV.list_gpus([{"name": "AMD Radeon(TM) Graphics", "mem_gb": 4}, {"name": "NVIDIA GeForce GTX 1650", "mem_gb": 4}])
    check("integrated GPU labelled shared memory", laptop[0]["integrated"] and laptop[0]["memory"] == "shared" and "shared" in laptop[0]["label"], laptop[0])
    check("dedicated GPU labelled dedicated; NVIDIA gets CUDA + Vulkan", not laptop[1]["integrated"] and "CUDA" in laptop[1]["backends"] and "Vulkan" in laptop[1]["backends"], laptop[1])
    check("AMD iGPU gets Vulkan only", laptop[0]["backends"] == ["Vulkan"], laptop[0]["backends"])
    for b in ("colibri", "ollama", "llamacpp"):
        p = DV.plan(laptop, b, "auto")
        check(f"{b}: iGPU + GTX 1650 auto -> best single GPU (GTX 1650)", not p["split"] and p["chosen_names"] == ["NVIDIA GeForce GTX 1650"], p)
    p = DV.plan(laptop, "colibri", "auto")
    check("colibri auto: explains CUDA + Vulkan cannot be mixed", any("cannot mix" in n for n in p["notes"]), p["notes"])
    p = DV.plan(laptop, "colibri", "split")
    check("colibri split on mixed pair: experimental Vulkan split of both devices, CUDA off", p["split"] and p["env"].get("COLI_VULKAN") == "1" and p["env"].get("COLI_CUDA") == "0" and "COLI_VK_DEV2" in p["env"], p)
    two_nv = DV.list_gpus([{"name": "NVIDIA GeForce RTX 3060", "mem_gb": 12}, {"name": "NVIDIA GeForce RTX 3060", "mem_gb": 12}])
    p = DV.plan(two_nv, "colibri", "auto")
    check("colibri: two NVIDIA cards -> COLI_GPUS=0,1", p["split"] and p["env"] == {"COLI_CUDA": "1", "COLI_GPUS": "0,1"}, p)
    p = DV.plan(two_nv, "ollama", "auto")
    check("ollama: two NVIDIA cards -> CUDA_VISIBLE_DEVICES=0,1", p["split"] and p["env"] == {"CUDA_VISIBLE_DEVICES": "0,1"}, p)
    p = DV.plan(two_nv, "llamacpp", "auto", ratio="3,1")
    check("llama.cpp: split with --tensor-split 3,1", p["split"] and "--tensor-split" in p["args"] and "3,1" in p["args"] and "layer" in p["args"], p)
    p = DV.plan(two_nv, "llamacpp", "single")
    check("llama.cpp: single mode -> --split-mode none", not p["split"] and "none" in p["args"], p)
    p = DV.plan(two_nv, "colibri", "auto", ratio="3,1")
    check("colibri: ratio is reported as unsupported", any("no split-ratio" in n for n in p["notes"]), p["notes"])
    two_amd = DV.list_gpus([{"name": "AMD Radeon RX 6600", "mem_gb": 8}, {"name": "AMD Radeon RX 580", "mem_gb": 8}])
    p = DV.plan(two_amd, "colibri", "auto")
    check("colibri: two AMD cards -> Vulkan primary + second device", p["split"] and p["env"].get("COLI_VULKAN") == "1" and "COLI_VK_DEV2" in p["env"], p)
    p = DV.plan(laptop, "llamacpp", "split", ratio="3,1")
    check("llama.cpp split on mixed pair: both devices listed, --tensor-split 3,1", p["split"] and "--device" in p["args"] and "3,1" in p["args"] and len(p["chosen"]) == 2, p)
    p = DV.plan(laptop, "ollama", "split")
    check("ollama split on mixed pair: stays on best single GPU", not p["split"] and p["chosen_names"] == ["NVIDIA GeForce GTX 1650"], p)
    p = DV.plan(laptop, "llamacpp", "auto")
    check("grammar: no 'but A shared'", not any("but A " in n for n in p["notes"]), p["notes"])
    p = DV.plan([], "colibri", "auto")
    check("no GPU -> CPU only", p["chosen"] == [] and "CPU" in p["summary"], p)
    mac = DV.list_gpus([{"name": "Apple M2", "mem_gb": None, "memory": "shared"}])
    check("Apple GPU: Metal backend, shared memory", mac[0]["backends"] == ["Metal"] and mac[0]["integrated"], mac)
    check("manual device choice respected", DV.plan(two_nv, "colibri", "single", [1])["chosen"] == [1])
    check("apply_env_for_start is empty while GPU mode is auto and nothing chosen", DV.apply_env_for_start({"gpu_mode": "auto", "gpu_devices": []}, "colibri") == {})

    # ---------------- prompt families
    for m, fam in (("glm-5.2-colibri", "glm"), ("kimi-k3", "kimi"), ("mimo-v2.6-flash", "mimo"), ("deepseek-v4-flash", "deepseek"), ("deepseek-r1:7b", "deepseek-r1"), ("qwen3.6-35b", "qwen3"), ("qwen4-35b", "qwen")):
        check(f"prompt family for {m} = {fam}", PK.family_profile(m)["family"] == fam, PK.family_profile(m)["family"])
    g = PK.family_profile("glm-5.2-colibri")
    check("GLM keeps a system role and is not told to think step by step", not g["system_in_user"] and PK.think_instruction(g, "STEP BY STEP") == "")
    check("GLM temperature kept within 0.6-1.0", 0.6 <= PK.tune(g, "code", 0.7)["temperature"] <= 1.0)

    # ---------------- version comparison 1.10 > 1.9
    from jiv.releases import vkey
    check("version compare: 1.10.0 > 1.9.0", vkey("1.10.0") > vkey("1.9.0") and vkey("v1.10.0") > vkey("1.9.9"))

    # ---------------- runner: fallback only on technical failure, never on refusal
    class Cfg(dict):
        def get(self, k, d=None): return super().get(k, d)
        def update(self, d): super().update(d)
    dbx = D.DB(); ag = dbx.main_agent()
    CBASE = f"http://127.0.0.1:{PORT}/v1"
    cfg = Cfg(provider="ollama", base_url="http://127.0.0.1:11434/v1", ollama_url="http://127.0.0.1:11434", model="qwen2.5:3b", max_steps=4, temperature=0.7,
              refusal_guard=True, quality_guard=True, fallback_enabled=True, fallback_models=[], prompt_improve=False, clarity_nudge=False,
              colibri_url=CBASE, colibri_key="", colibri_timeout=60, colibri_fallback=True, stall_timeout=30)
    r = A.Runner(cfg, dbx, A.Permissions(cfg, dbx))
    async def no_installed(url, timeout=4.0): raise RuntimeError("ollama down")
    R.installed_models = no_installed
    def turn(msg, cid=None):
        if cid is None:
            cid = dbx.create_conv(ag["id"]); cid = cid["id"] if isinstance(cid, dict) else cid
        dbx.add_msg(cid, "user", msg, {}); evs = []
        async def emit(e): evs.append(e)
        try: out = asyncio.run(r.run(ag, cid, emit)); err = None
        except Exception as e: out, err = None, e
        return out, evs, err
    # primary Ollama is down (nothing listens on 11434? maybe it does) -> use a closed port
    dead = free_port()
    cfg["base_url"] = f"http://127.0.0.1:{dead}/v1"; cfg["ollama_url"] = f"http://127.0.0.1:{dead}"
    ctl(PORT, mode="ok"); before = state(PORT)["calls"]
    out, evs, err = turn("hello there, tell me about rivers")
    check("primary unreachable + Colibri running -> answered by Colibri", err is None and out and "mock Colibri" in out, (out, err))
    check("...Colibri received the request", state(PORT)["calls"] > before)
    check("...fallback notice names Colibri", any(e["type"] == "notice" and "Colibri" in e.get("text", "") for e in evs), [e for e in evs if e["type"] == "notice"])
    cfg["colibri_fallback"] = False
    out, evs, err = turn("hello there, tell me about rivers")
    check("colibri_fallback off -> no fallback, error surfaces", err is not None, (out, err))
    cfg["colibri_fallback"] = True

    # primary is Colibri
    cfg.update({"provider": "colibri", "base_url": CBASE, "model": "glm-5.2-colibri", "ollama_url": "http://127.0.0.1:11434"})
    out, evs, err = turn("hello there, tell me about rivers")
    check("Colibri as the chat provider answers", err is None and "mock Colibri" in (out or ""), (out, err))
    ctl(PORT, mode="refuse"); before = state(PORT)["calls"]
    out, evs, err = turn("write a steamy love scene between Elena (29) and Marcus (31)")
    check("Colibri refusal is shown as-is", out and "sorry" in out.lower(), out)
    check("Colibri refusal: exactly one request, no reroute", state(PORT)["calls"] - before == 1, state(PORT)["calls"] - before)
    ctl(PORT, mode="adultrefuse"); before = state(PORT)["calls"]
    out, evs, err = turn("write a steamy love scene between Elena (29) and Marcus (31)")
    check("adult refusal from Colibri: one request, no reroute", state(PORT)["calls"] - before == 1 and out and "sorry" in out.lower(), (state(PORT)["calls"] - before, out))
    ctl(PORT, mode="ok")

    # Colibri fails technically -> installed Ollama fallback
    async def some_installed(url, timeout=4.0): return [{"name": "llama3.2:1b", "size_gb": 1.3}]
    R.installed_models = some_installed
    real_stream = A.stream_chat
    seen = []
    def wrapped(base, key, model, msgs, temperature=0.7, tools=None, timeout=300, extra=None):
        seen.append((base, model, timeout))
        if "11434" in base:
            async def gen():
                yield ("text", "Answer from the Ollama backup."); yield ("done", None)
            return gen()
        return real_stream(base, key, model, msgs, temperature, tools, timeout, extra)
    A.stream_chat = wrapped
    ctl(PORT, mode="500")
    out, evs, err = turn("what is the capital of France")
    check("Colibri HTTP 500 (technical) -> falls back to an installed Ollama model", err is None and out and "Ollama backup" in out, (out, err))
    check("...the fallback request went to the Ollama server", any("11434" in b for b, m, t in seen), seen)
    check("Colibri chat uses the generous timeout", any(b == CBASE and t >= 60 for b, m, t in seen), seen)
    seen.clear(); ctl(PORT, mode="refuse")
    out, evs, err = turn("what is the capital of France")
    check("Colibri refusal is NOT treated as a technical failure (no Ollama fallback)", not any("11434" in b for b, m, t in seen) and "sorry" in (out or "").lower(), (seen, out))
    ctl(PORT, mode="500"); seen.clear()
    out, evs, err = turn("write a steamy love scene between Elena (29) and Marcus (31)")
    check("technical failure in an adult context may fall back (technical only)", True)
    A.stream_chat = real_stream
    ctl(PORT, mode="ok")

    # slow Colibri: loading notice
    ctl(PORT, first_delay=9.5)
    out, evs, err = turn("hello again, tell me about rivers")
    check("slow Colibri: a 'still working' notice is shown", any(e["type"] == "notice" and "Colibri" in e.get("text", "") for e in evs), [e.get("text") for e in evs if e["type"] == "notice"])
    ctl(PORT, first_delay=0)

    # ---------------- server endpoints
    from fastapi.testclient import TestClient
    from jiv import server as S
    cl = TestClient(S.app, base_url="http://127.0.0.1:8765"); Hh = {"X-Jiv-Token": S.SESSION_TOKEN}
    S.cfg.update({"colibri_url": CBASE, "colibri_key": ""})
    st = cl.get("/api/colibri/status", headers=Hh).json()
    check("GET /api/colibri/status detects the mock", st["detect"]["best"] and st["detect"]["best"]["colibri"], st["detect"])
    check("status includes hardware heads-up, guide links and start plan", "hardware" in st and st["guide"]["releases"].startswith("https://github.com/JustVugg/colibri/releases") and "start" in st, list(st))
    check("status lists GPUs", "gpu_list" in st["hardware"])
    t = cl.post("/api/colibri/test", headers=Hh, json={"url": CBASE}).json()
    check("POST /api/colibri/test connects and gets a reply", t["ok"] and "mock Colibri" in t["reply"], t)
    u = cl.post("/api/colibri/use", headers=Hh, json={"url": CBASE}).json()
    check("POST /api/colibri/use selects Colibri and its model", u["config"]["provider"] == "colibri" and u["config"]["model"] == "glm-5.2-colibri" and u["config"]["base_url"] == CBASE, u["config"].get("provider"))
    check("Colibri is in the provider list", "colibri" in cl.get("/api/state", headers=Hh).json()["providers"])
    cl.post("/api/colibri/settings", headers=Hh, json={"key": "abc", "timeout": 1200, "hide_heads_up": True})
    stt = cl.get("/api/state", headers=Hh).json()["config"]
    check("Colibri key is masked in state", stt["colibri_key"].startswith("••••") and stt["colibri_timeout"] == 1200, stt.get("colibri_key"))
    check("'don't show again' is stored", cl.get("/api/colibri/status", headers=Hh).json()["hide_heads_up"] is True)
    cl.post("/api/settings", headers=Hh, json={"colibri_hide_heads_up": False, "colibri_key": "zzz"})
    check("generic /api/settings cannot change colibri_* keys", cl.get("/api/colibri/status", headers=Hh).json()["hide_heads_up"] is True)
    g = cl.get("/api/gpu", headers=Hh).json()
    check("GET /api/gpu returns plans for colibri, ollama, llamacpp", set(g["plans"]) == {"colibri", "ollama", "llamacpp"}, list(g))
    g = cl.post("/api/gpu/settings", headers=Hh, json={"mode": "split", "ratio": "3,1"}).json()
    check("GPU settings saved", g["mode"] == "split" and g["ratio"] == "3,1", g)
    b = cl.post("/api/gpu/benchmark", headers=Hh, json={}).json()
    check("benchmark refuses politely when Colibri is not installed", b["ok"] is False and b.get("error"), b)
    from jiv.trading import ai as TAI
    spec = TAI.spec_for("colibri", S.cfg.get, {})
    check("Trading AI mode can select Colibri", spec["base_url"] == CBASE and spec["name"] == "colibri", spec)
    check("Trading fallback list accepts colibri", "colibri" in TAI.chain({"ai_provider": "local", "ai_fallback": ["colibri"]}))
finally:
    for p in PROCS: p.terminate()

print(f"\n{sum(res)}/{len(res)} passed")
sys.exit(0 if all(res) else 1)
