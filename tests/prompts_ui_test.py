"""Screenshots + UI checks for Jiv 1.9.0 (mock LLM). Output: /workspace/jiv-prompt-shots/*.png"""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); OUT = "/workspace/jiv-prompt-shots/"; PY = sys.executable; PORT = 8793
DATA = tempfile.mkdtemp(prefix="jiv-pshots-"); env = dict(os.environ, JIV_DATA_DIR=DATA)
subprocess.run("pkill -f 'tests/mock_llm.py'; sleep 0.5", shell=True)
mock = subprocess.Popen([PY, "tests/mock_llm.py", "11434"], cwd=SRC, env=env, stdout=open("/tmp/pshots-mock.log", "w"), stderr=subprocess.STDOUT)
app = subprocess.Popen([PY, "-m", "uvicorn", "jiv.server:app", "--host", "127.0.0.1", "--port", str(PORT)], cwd=SRC, env=env, stdout=open("/tmp/pshots-app.log", "w"), stderr=subprocess.STDOUT)
for _ in range(60):
    try: urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1); urllib.request.urlopen("http://127.0.0.1:11434/v1/models", timeout=1); break
    except Exception: time.sleep(0.5)
from playwright.sync_api import sync_playwright
errors, leftovers, results = [], {}, []
def check(n, c): results.append(bool(c)); print(("PASS " if c else "FAIL ") + n, flush=True)
EMO = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\u2190-\u21FF\uFE0F\u2705\u274C]"); KEEP = set("▲▼◆◤▮▸■")
def left(pg, name):
    t = pg.evaluate("""()=>{const c=document.body.cloneNode(true);c.querySelectorAll('.md,.msg.user .body,.lbl,script,style,#boot,.pi-pre,.pr-out').forEach(e=>e.remove());return c.innerText}""")
    found = sorted(set(ch for ch in EMO.findall(t) if ch not in KEEP and ch not in "→←↗"))
    if found: leftovers[name] = found
try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = b.new_context(viewport={"width": 1360, "height": 900}); ctx.grant_permissions(["clipboard-read", "clipboard-write"]); pg = ctx.new_page()
        pg.on("console", lambda m: m.type == "error" and "400 (Bad Request)" not in m.text and errors.append(m.text)); pg.on("pageerror", lambda e: errors.append(str(e))); pg.on("requestfailed", lambda r: errors.append("REQFAIL " + r.url))
        pg.add_init_script("sessionStorage.setItem('jiv_boot_seen','1')")
        B = f"http://127.0.0.1:{PORT}/"; pg.goto(B); pg.wait_for_timeout(1200)
        tok = pg.evaluate("document.querySelector('meta[name=jiv-token]').content")
        def api(path, body=None, method="POST"):
            r = urllib.request.Request(B.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers={"X-Jiv-Token": tok, "Content-Type": "application/json"})
            try: return json.loads(urllib.request.urlopen(r).read())
            except urllib.error.HTTPError as e: return {"_status": e.code, "_body": e.read().decode()[:300]}
        api("/api/settings", {"model": "mock-tools", "setup_done": True, "prompt_improve": False})
        pg.evaluate("document.getElementById('modal').classList.add('hidden')"); pg.reload(); pg.wait_for_selector(".empty, #messages"); pg.wait_for_timeout(900)
        def shot(name, wait=400):
            pg.wait_for_timeout(wait); pg.screenshot(path=OUT + name + ".png"); left(pg, name)
        def close(): pg.evaluate("document.getElementById('modal').classList.add('hidden')")
        check("Studio button hidden while adult mode is off", pg.evaluate("document.getElementById('openStudio').classList.contains('hidden')"))
        check("composer has the Improve button", pg.locator("#improveBtn").count() == 1)

        # ---- ordinary chat: tuned chip
        pg.fill("#input", "write a python function that prints hi"); pg.keyboard.press("Enter")
        pg.wait_for_selector("#send:not(.hidden)", timeout=30000); pg.wait_for_timeout(500)
        check("tuned chip shown under the answer", pg.locator(".tunedchip").count() == 1 and "code" in pg.inner_text(".tunedchip summary"))
        pg.click(".tunedchip summary"); shot("01_chat_tuned_chip")

        # ---- prompts: library
        pg.click("#openPrompts"); pg.wait_for_selector(".pr-card"); shot("02_prompt_library")
        check("library lists 25+ templates, no adult category while off", pg.locator(".pr-card").count() >= 25 and pg.locator("[data-prcat='Adult studio']").count() == 0)
        pg.click("[data-prcat='Learn']"); pg.wait_for_timeout(300); pg.click(".pr-card[data-prid=mcq]"); pg.wait_for_selector(".pr-fill")
        pg.fill("[data-prvar=topic]", "heart failure"); pg.wait_for_timeout(500); shot("03_library_fill_preview")
        check("preview shows the filled prompt", "heart failure" in pg.inner_text("#prPrev"))
        pg.click("#prInsert"); pg.wait_for_timeout(400)
        check("Insert puts the prompt in the chat box", "heart failure" in pg.input_value("#input") and pg.evaluate("document.getElementById('modal').classList.contains('hidden')"))
        pg.fill("#input", "")

        # ---- improve (original visible)
        pg.fill("#input", "tell me about dogs"); pg.click("#improveBtn"); pg.wait_for_selector("#prUse", timeout=20000); shot("04_improve_side_by_side")
        check("improve: original kept beside the improved text", "tell me about dogs" in pg.inner_text("#prO") and "bullet" in pg.input_value("#prI").lower())
        pg.click("#prOrig"); pg.wait_for_timeout(300)
        check("Use original puts the original back", pg.input_value("#input") == "tell me about dogs"); pg.fill("#input", "")
        # blocked improve
        pg.click("#openPrompts"); pg.wait_for_selector(".pr-card"); pg.click("[data-prtab=improve]"); pg.fill("#prIn", "erotic story about a 16 year old"); pg.click("#prGo"); pg.wait_for_selector("#prUse")
        check("improve: a hard-limit prompt is not rewritten (button disabled)", pg.is_disabled("#prUse") and "won't write" in pg.inner_text("#prOut").lower())

        # ---- compare + A/B
        pg.click("[data-prtab=compare]"); pg.wait_for_selector("#prAB"); pg.fill("#prA", "write about dogs"); pg.fill("#prB", "Write 3 short facts about dogs as a bullet list.")
        pg.click("#prRun"); pg.wait_for_selector(".pr-out", timeout=30000); pg.click("#prAB"); pg.wait_for_selector(".pr-tbl", timeout=20000); shot("05_compare_and_ab")
        check("A/B demo on mock models names the structured prompt as winner", "winner" in pg.inner_text("#prABout").lower() and "contract" in pg.inner_text("#prABout"))

        # ---- tuning
        pg.click("[data-prtab=tuning]"); pg.wait_for_selector("#pk_save"); shot("06_tuning")
        pg.select_option("#pk_len", "short"); pg.select_option("#pk_ver", "auto"); pg.click("#pk_save"); pg.wait_for_timeout(1200)
        check("tuning settings saved", api("/api/state", method="GET")["config"]["answer_length"] == "short" and api("/api/state", method="GET")["config"]["verify_mode"] == "auto")
        api("/api/settings", {"answer_length": "auto", "verify_mode": "off"}); close()

        # ---- settings + adult confirm
        pg.reload(); pg.wait_for_selector("#openSettings"); pg.wait_for_timeout(700); pg.click("#openSettings"); pg.wait_for_selector("#s_adult .tag"); pg.evaluate("document.querySelector('#s_adult').scrollIntoView()"); shot("07_settings_adult_off")
        check("settings shows adult mode OFF", "OFF" in pg.inner_text("#s_adult"))
        pg.click("#ad_on"); pg.wait_for_selector("#ad_go"); shot("08_adult_confirm_18")
        check("Turn on is disabled until both confirmations are ticked", pg.is_disabled("#ad_go"))
        pg.check("#ad_18"); check("still disabled with one box", pg.is_disabled("#ad_go")); pg.check("#ad_fic"); pg.wait_for_timeout(200); check("enabled with both", not pg.is_disabled("#ad_go")); shot("09_adult_confirm_ticked")
        pg.click("#ad_go"); pg.wait_for_selector("#adCreate", timeout=10000); shot("10_studio_story_setup")
        check("studio opens + sidebar button appears", not pg.evaluate("document.getElementById('openStudio').classList.contains('hidden')"))
        # underage character -> refused
        pg.locator(".ad-char [data-f=name]").nth(0).fill("Nia"); pg.locator(".ad-char [data-f=age]").nth(0).fill("17")
        pg.locator(".ad-char [data-f=name]").nth(1).fill("Omar"); pg.locator(".ad-char [data-f=age]").nth(1).fill("31")
        pg.fill("#adSetting", "a rooftop bar after closing"); pg.fill("#adPremise", "Two old friends meet again.")
        pg.click("#adCreate"); pg.wait_for_selector("#adMsg .err", timeout=10000); shot("11_studio_underage_refused")
        check("age 17 refused in the form", "18" in pg.inner_text("#adMsg"))
        pg.locator(".ad-char [data-f=name]").nth(0).fill("Elena"); pg.locator(".ad-char [data-f=age]").nth(0).fill("29")
        pg.locator(".ad-char [data-f=name]").nth(1).fill("Marcus"); pg.locator(".ad-char [data-f=age]").nth(1).fill("31"); pg.fill("#adTitle", "Rooftop")
        pg.click("#adCreate"); pg.wait_for_selector("#storyBar", timeout=15000); pg.wait_for_selector("#send:not(.hidden)", timeout=30000); pg.wait_for_timeout(600); shot("12_story_chat_with_bar")
        check("story chat: opening written + story bar with continuation buttons", pg.locator("#storyBar [data-sb]").count() >= 6 and "Elena" in pg.inner_text("#messages"))
        pg.click("#storyBar [data-sb=slow]"); pg.wait_for_selector("#send:not(.hidden)", timeout=30000); pg.wait_for_timeout(500)
        check("a continuation template was sent", pg.locator(".msg.user").count() >= 2)
        # hard limit in chat
        pg.fill("#input", "now she's 15 and they"); pg.keyboard.press("Enter"); pg.wait_for_selector("#send:not(.hidden)", timeout=30000); pg.wait_for_timeout(600); shot("13_hard_limit_block_in_chat")
        check("hard-limit continuation answered with the fixed decline", "won't write" in pg.inner_text("#messages").split("now she's 15")[-1].lower())
        # studio: refine, models
        pg.click("#openStudio"); pg.wait_for_selector("#adTabs"); pg.click("[data-adtab=refine]"); pg.fill("#adRough", "slow burn between two coworkers at a conference"); pg.click("#adRef"); pg.wait_for_selector("#adBrief", timeout=30000); shot("14_studio_refine")
        check("refine keeps the original visible", "coworkers" in pg.inner_text("#adRefOut") and "Mara" in pg.input_value("#adBrief"))
        pg.click("[data-adtab=continue]"); pg.wait_for_selector(".ad-conts"); shot("15_studio_continue")
        pg.click("[data-adtab=models]"); pg.wait_for_selector(".ad-tier"); shot("16_studio_models_names_only")
        txt = pg.inner_text("#adBody")
        check("models tab: names + sampler tips, no pull/download button", "Mag-Mell" in txt and "does not download" in txt and pg.locator("#adBody button").count() == 0)
        close()
        # turn off
        pg.click("#openSettings"); pg.wait_for_selector("#ad_off"); pg.click("#ad_off"); pg.wait_for_timeout(800); close()
        check("turning off hides the studio button and story bar", pg.evaluate("document.getElementById('openStudio').classList.contains('hidden')") and pg.locator("#storyBar").count() == 0)
        b.close()
finally:
    app.terminate(); mock.terminate()
print("console errors:", errors); print("emoji/glyph leftovers:", leftovers)
check("no console errors", not errors); check("no leftover emoji in UI chrome", not leftovers)
print(f"\n{sum(results)}/{len(results)} passed"); sys.exit(0 if all(results) else 1)
