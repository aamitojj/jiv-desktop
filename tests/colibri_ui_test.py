"""Screenshots + UI checks for Jiv 1.10.0 Colibri panel (mock Colibri on 8000, mock Ollama LLM on 11434)."""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
SRC = "/workspace/jiv-desktop"; OUT = "/workspace/jiv-colibri-shots/"; PY = sys.executable; PORT = 8794
DATA = tempfile.mkdtemp(prefix="jiv-cshots-"); env = dict(os.environ, JIV_DATA_DIR=DATA)
subprocess.run("pkill -f 'tests/mock_llm.py'; pkill -f 'tests/mock_colibri.py'; sleep 0.5", shell=True)
procs = [subprocess.Popen([PY, "tests/mock_llm.py", "11434"], cwd=SRC, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
         subprocess.Popen([PY, "tests/mock_colibri.py", "8000"], cwd=SRC, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
         subprocess.Popen([PY, "-m", "uvicorn", "jiv.server:app", "--host", "127.0.0.1", "--port", str(PORT)], cwd=SRC, env=env, stdout=open("/tmp/cshots-app.log", "w"), stderr=subprocess.STDOUT)]
for _ in range(60):
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1); urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=1); break
    except Exception: time.sleep(0.5)
from playwright.sync_api import sync_playwright
errors, results = [], []
def check(n, c): results.append(bool(c)); print(("PASS " if c else "FAIL ") + n, flush=True)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = b.new_context(viewport={"width": 1360, "height": 900}).new_page()
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text)); pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("dialog", lambda d: d.accept())
        pg.add_init_script("sessionStorage.setItem('jiv_boot_seen','1')")
        B = f"http://127.0.0.1:{PORT}/"; pg.goto(B); pg.wait_for_timeout(1200)
        tok = pg.evaluate("document.querySelector('meta[name=jiv-token]').content")
        def api(path, body=None, method="POST"):
            r = urllib.request.Request(B.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers={"X-Jiv-Token": tok, "Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(r).read())
        api("/api/settings", {"model": "mock-tools", "setup_done": True, "prompt_improve": False})
        pg.evaluate("document.getElementById('modal').classList.add('hidden')"); pg.reload(); pg.wait_for_selector("#openSettings"); pg.wait_for_timeout(800)
        def open_panel():
            pg.click("#openSettings"); pg.wait_for_selector("#cbStatus"); pg.wait_for_timeout(500)
            pg.evaluate("document.querySelector('#s_colibri').scrollIntoView()")
        open_panel()
        pg.screenshot(path=OUT + "01_settings_colibri_panel.png")
        check("Colibri is in the provider list", "Colibri" in pg.inner_text("#s_provider"))
        check("panel detects the mock Colibri", "Colibri is running" in pg.inner_text("#cbStatus"))
        pg.click("#cbDetect"); pg.wait_for_timeout(1500)
        check("Detect lists the model", "glm-5.2-colibri" in pg.inner_text("#cbMsg") and pg.locator("#cbModel option").count() >= 1)
        pg.screenshot(path=OUT + "02_detect_models.png")
        pg.click("#cbTest"); pg.wait_for_timeout(2500)
        check("Test connection gets a reply", "Connected" in pg.inner_text("#cbMsg"))
        pg.evaluate("document.querySelector('#cbHwHost').scrollIntoView()"); pg.screenshot(path=OUT + "03_hardware_heads_up_and_gpus.png")
        hw = pg.inner_text("#cbHwHost")
        check("hardware heads-up is informational and mentions the detected machine", "information only" in hw and "Detected on this computer" in hw)
        check("GPU table present", pg.locator(".cb-gpus, #cbGpuList").count() >= 1)
        pg.check("#cbHideHw"); pg.wait_for_timeout(800)
        check("don't show again hides the heads-up", pg.locator("#cbHw").count() == 0 and pg.locator("#cbShowHw").count() == 1)
        pg.screenshot(path=OUT + "04_heads_up_hidden.png")
        pg.click("#cbShowHw"); pg.wait_for_timeout(800)
        check("heads-up can be shown again", pg.locator("#cbHw").count() == 1)
        pg.select_option("#cbGpuMode", "split"); pg.click("#cbGpuSave"); pg.wait_for_timeout(800)
        pg.evaluate("document.querySelector('#cbPlans').scrollIntoView()"); pg.screenshot(path=OUT + "05_gpu_plans.png")
        check("GPU plans shown for Colibri, Ollama and llama.cpp", all(x in pg.inner_text("#cbPlans") for x in ("Colibri", "Ollama", "llama.cpp")))
        pg.evaluate("document.querySelector('#cbStart').scrollIntoView()"); pg.screenshot(path=OUT + "06_setup_guide_and_start.png")
        check("guide links to official releases", pg.locator("#s_colibri a[href*='github.com/JustVugg/colibri/releases']").count() == 1)
        check("Start Colibri disabled when not installed", pg.is_disabled("#cbStart"))
        pg.click("#cbUse"); pg.wait_for_timeout(1200)
        st = api("/api/state", method="GET")["config"]
        check("Use Colibri switches the provider", st["provider"] == "colibri" and st["model"] == "glm-5.2-colibri")
        pg.reload(); pg.wait_for_selector("#input"); pg.wait_for_timeout(800)
        pg.screenshot(path=OUT + "07_chat_provider_colibri.png")
        check("model badge shows Colibri", "Colibri" in pg.inner_text("#modelBadge"))
        pg.fill("#input", "hello colibri"); pg.keyboard.press("Enter"); pg.wait_for_selector("#send:not(.hidden)", timeout=40000); pg.wait_for_timeout(500)
        pg.screenshot(path=OUT + "08_chat_answer_from_colibri.png")
        check("chat answer comes from Colibri", "mock Colibri" in pg.inner_text("#messages"))
        # trading provider list
        b.close()
finally:
    for x in procs: x.terminate()
print("console errors:", errors)
check("no console errors", not errors)
print(f"\n{sum(results)}/{len(results)} passed"); sys.exit(0 if all(results) else 1)
