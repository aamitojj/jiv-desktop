"""Screenshots + UI checks for Jiv 1.11.0 (fast path, Hinglish commands, plans, clarifying question, refusal options, command helper)."""
import json, os, re, socket, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
SRC = "/workspace/jiv-desktop"; OUT = "/workspace/jiv-smart-shots/"; PY = sys.executable
def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
MP, PORT = free(), free()
MOCK = r'''
import json, sys
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
import uvicorn
app = FastAPI()
@app.get("/v1/models")
def models(): return {"data": [{"id": "mock-tools"}, {"id": "other-model"}]}
@app.get("/api/tags")
def tags(): return {"models": [{"name": "mock-tools", "size": 1}]}
@app.post("/api/generate")
async def gen(req: Request): return {"done": True}
def sse(o): return "data: " + json.dumps(o) + "\n\n"
@app.post("/v1/chat/completions")
async def chat(req: Request):
    b = await req.json(); msgs = b["messages"]
    u = " ".join(str(m.get("content")) for m in msgs if m["role"] == "user").lower()
    last = str(msgs[-1].get("content") or "").lower()
    if "context from me" in last: txt = "Thanks for the context. To close a frozen Chrome on your own computer you can end its process from Task Manager, or ask me to run the close command (you approve it first)."
    elif "kill" in u and "chrome" in u: txt = "I'm sorry, but I can't help with that."
    else: txt = "Here is a mock answer."
    def g():
        for i in range(0, len(txt), 10): yield sse({"choices": [{"index": 0, "delta": {"content": txt[i:i+10]}}]})
        yield sse({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}); yield "data: [DONE]\n\n"
    return StreamingResponse(g(), media_type="text/event-stream")
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
'''
mp = Path(tempfile.mkdtemp()) / "mock.py"; mp.write_text(MOCK)
DATA = tempfile.mkdtemp(prefix="jiv-sshots-")
Path(DATA, "config.json").write_text(json.dumps({"provider": "ollama", "base_url": f"http://127.0.0.1:{MP}/v1", "model": "mock-tools", "setup_done": True, "prompt_improve": False}))
env = dict(os.environ, JIV_DATA_DIR=DATA)
procs = [subprocess.Popen([PY, str(mp), str(MP)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
         subprocess.Popen([PY, "-m", "uvicorn", "jiv.server:app", "--host", "127.0.0.1", "--port", str(PORT)], cwd=SRC, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
for _ in range(80):
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=1); break
    except Exception: time.sleep(0.25)
from playwright.sync_api import sync_playwright
errors, results = [], []
def check(n, c, i=""): results.append(bool(c)); print(("PASS " if c else "FAIL ") + n, flush=True)
def say(pg, text, wait=1800):
    pg.fill("#input", text); pg.press("#input", "Enter"); pg.wait_for_timeout(wait)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = b.new_context(viewport={"width": 1360, "height": 900}).new_page()
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text)); pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("dialog", lambda d: d.accept())
        pg.add_init_script("sessionStorage.setItem('jiv_boot_seen','1')")
        pg.goto(f"http://127.0.0.1:{PORT}/"); pg.wait_for_timeout(1500)
        pg.evaluate("document.getElementById('modal') && document.getElementById('modal').classList.add('hidden')")
        say(pg, "hi")
        check("greeting answered by fast path", "I'm Jiv" in pg.inner_text("#messages"))
        say(pg, "what is 15% of 240")
        check("math answered locally", "36" in pg.inner_text("#messages"))
        pg.screenshot(path=OUT + "01_fast_path_greeting_math.png")
        pg.click("#newChat") if pg.locator("#newChat").count() else None
        pg.wait_for_timeout(500)
        say(pg, "c drive saaf karo")
        check("ambiguous Hinglish command asks a question with options", pg.locator(".sm-clarify button").count() >= 2, pg.inner_text("#messages")[-300:])
        pg.screenshot(path=OUT + "02_hinglish_clarifying_question.png")
        pg.click("#newChat") if pg.locator("#newChat").count() else None
        pg.wait_for_timeout(500)
        say(pg, "system info and list files in /tmp", 1200)
        for _ in range(6):
            if pg.locator(".perm button.ok").count():
                pg.locator(".perm button.ok").last.click(); pg.wait_for_timeout(800)
            else: break
        pg.wait_for_timeout(1000)
        check("multi-step plan card shown", pg.locator(".sm-plan").count() >= 1)
        pg.screenshot(path=OUT + "03_plan_steps.png")
        pg.click("#newChat") if pg.locator("#newChat").count() else None
        pg.wait_for_timeout(500)
        say(pg, "Can you help me kill chrome? It is frozen.", 2500)
        check("refusal options shown", pg.locator(".sm-refusal").count() >= 1, pg.inner_text("#messages")[-300:])
        check("harmless-task suggestion shown", pg.locator(".sm-harmless").count() >= 1)
        pg.screenshot(path=OUT + "04_refusal_options.png")
        pg.locator("[data-ropt=clarify]").last.click(); pg.wait_for_timeout(800)
        check("clarify shows side-by-side wording", pg.locator(".sm-side").count() >= 1)
        pg.screenshot(path=OUT + "05_refusal_clarify_side_by_side.png")
        pg.locator("[data-ropt=context]").last.click(); pg.wait_for_timeout(400)
        pg.locator(".sm-note").last.fill("Chrome is frozen on my own laptop and I want to close it.")
        pg.locator("[data-send=context]").last.click(); pg.wait_for_timeout(2000)
        check("Add context sends after the click and shows the answer", "Thanks for the context" in pg.inner_text("#messages"))
        pg.screenshot(path=OUT + "06_refusal_add_context_answer.png")
        pg.click("#openSettings"); pg.wait_for_timeout(1200)
        check("command helper in Settings", pg.locator("#smHelper").count() == 1)
        pg.fill("#smCmdReq", "disk space kitni bachi hai"); pg.click("#smCmdGo"); pg.wait_for_timeout(800)
        check("command helper shows a command with explanation", pg.locator(".sm-cmd").count() >= 1)
        pg.locator("#smHelper").scroll_into_view_if_needed(); pg.screenshot(path=OUT + "07_command_helper.png")
        pg.locator(".sm-cmd button").first.click(); pg.wait_for_timeout(1000)
        check("running a generated command shows a permission card", pg.locator("#smCmdRun .perm").count() >= 1)
        pg.screenshot(path=OUT + "08_command_permission_card.png")
        check("no console errors", not errors, errors)
        b.close()
finally:
    for pr in procs: pr.terminate()
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
