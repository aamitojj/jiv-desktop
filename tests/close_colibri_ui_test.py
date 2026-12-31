"""Jiv 1.20.2: every close/dismiss control closes, in every theme, plus Esc. Colibri stays visible."""
import json, os, socket, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEMES = ["ivory", "jarvis", "dark", "light"]

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def start(theme):
    port = free_port()
    data = tempfile.mkdtemp(prefix="jiv-close-")
    (Path(data) / "config.json").write_text(json.dumps({
        "theme": theme, "ivory_migrated": True, "provider": "ollama", "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b", "onboarded": True, "setup_done": True, "tips_dismissed": False,
    }))
    env = dict(os.environ, JIV_DATA_DIR=data, JIV_PORT=str(port), JIV_NO_BROWSER="1")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "jiv.server:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            if urllib.request.urlopen(url + "/", timeout=1).status == 200:
                return proc, url
        except Exception:
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("server did not start")

def hidden(pg):
    return pg.evaluate("() => document.getElementById('modal').classList.contains('hidden')")

def click_glyph(pg, locator):
    inner = locator.locator("img, svg, span.jic, span.jic-3d").first
    if inner.count():
        inner.click(timeout=4000)
    else:
        locator.click(timeout=4000)

def main():
    from playwright.sync_api import sync_playwright
    failures = []
    def check(name, ok):
        print(("PASS " if ok else "FAIL ") + name)
        if not ok:
            failures.append(name)

    dialogs = [
        ("settings", "#openSettings"),
        ("models", "#openModels"),
        ("updates", "#openUpdates"),
        ("memory", "#openMemory"),
        ("skills", "#openSkills"),
        ("languages", "#openLanguages"),
        ("builder", "#openBuilder"),
        ("batch", "#openBatch"),
        ("trading", "#openTrading"),
        ("prompts", "#openPrompts"),
        ("media", "#openMedia"),
        ("setup", "#openSetupCenter"),
    ]
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl"])
        for theme in THEMES:
            proc, url = start(theme)
            try:
                pg = browser.new_page(viewport={"width": 1366, "height": 840})
                pg.goto(url, wait_until="networkidle")
                pg.wait_for_timeout(1800)
                check(theme+' theme is active', pg.evaluate('() => document.documentElement.dataset.theme') == theme)
                for name, sel in dialogs:
                    if pg.locator(sel).count() == 0:
                        check(f"{theme} {name} opener exists", False)
                        continue
                    pg.locator(sel).click()
                    pg.wait_for_timeout(900)
                    opened = not hidden(pg)
                    closes = pg.locator("#modal [data-close]")
                    if not opened or closes.count() == 0:
                        check(f"{theme} {name} opened with a close control", False)
                        pg.keyboard.press("Escape")
                        continue
                    click_glyph(pg, closes.first)
                    pg.wait_for_timeout(350)
                    check(f"{theme} {name} X closes", hidden(pg))
                    if not hidden(pg):
                        pg.keyboard.press("Escape")
                        pg.wait_for_timeout(200)
                    # Esc
                    pg.locator(sel).click()
                    pg.wait_for_timeout(700)
                    pg.keyboard.press("Escape")
                    pg.wait_for_timeout(250)
                    check(f"{theme} {name} Esc closes", hidden(pg))

                # tips hide
                if pg.locator("#tips [data-closetips]").count():
                    pg.evaluate("() => document.getElementById('tips').classList.remove('hidden')")
                    click_glyph(pg, pg.locator("#tips [data-closetips]").first)
                    pg.wait_for_timeout(250)
                    check(f"{theme} tips X hides tips", pg.evaluate("() => document.getElementById('tips').classList.contains('hidden')"))

                # ivory notice dismiss
                if pg.locator("#ivoryDismiss").count() and pg.evaluate("() => !document.getElementById('ivoryNotice').classList.contains('hidden')"):
                    pg.locator("#ivoryDismiss").click()
                    pg.wait_for_timeout(250)
                    check(f"{theme} ivory notice dismiss", pg.evaluate("() => document.getElementById('ivoryNotice').classList.contains('hidden')"))

                # toast dismiss
                pg.evaluate("""() => {
                  const host = document.getElementById('toasts') || (() => { const d = document.createElement('div'); d.id = 'toasts'; document.body.append(d); return d; })();
                }""")
                pg.evaluate("() => { if (window.toast) toast('hello', {ms: 0}); }")
                pg.wait_for_timeout(400)
                if pg.locator(".toast-x").count():
                    click_glyph(pg, pg.locator(".toast-x").first)
                    pg.wait_for_timeout(250)
                    check(f"{theme} toast X dismisses", pg.locator(".toast").count() == 0)
                else:
                    check(f"{theme} toast X present", False)

                # attachment chip remove
                pg.set_input_files("#attachInput", {"name": "note.txt", "mimeType": "text/plain", "buffer": b"hello chip"})
                pg.wait_for_timeout(1200)
                chip_x = pg.locator("[data-rmatt]")
                if chip_x.count():
                    before = chip_x.count()
                    click_glyph(pg, chip_x.first)
                    pg.wait_for_timeout(400)
                    check(f"{theme} file chip X removes chip", pg.locator("[data-rmatt]").count() < before)
                else:
                    check(f"{theme} file chip X present", False)

                # Colibri visible in provider settings
                pg.locator("#openSettings").click()
                pg.wait_for_timeout(1000)
                opts = pg.evaluate("() => [...document.querySelectorAll('#s_provider option')].map(o => o.value)")
                check(f"{theme} Colibri in provider list", "colibri" in opts)
                check(f"{theme} Colibri shortcut visible", pg.locator("#s_colibriJump").is_visible())
                pg.locator("#s_colibriJump").click()
                pg.wait_for_timeout(500)
                check(f"{theme} Colibri panel rendered", "Colibri" in pg.inner_text("#s_colibri"))
                check(f"{theme} glow slider present", pg.locator("#s_glow").count() == 1)
                pg.keyboard.press("Escape")
                pg.wait_for_timeout(200)

                pg.locator("#openModels").click()
                pg.wait_for_timeout(900)
                check(f"{theme} Colibri in Manage models", pg.locator("#modelsColibri").count() == 1)
                pg.keyboard.press("Escape")

                pg.locator("#openSetupCenter").click()
                pg.wait_for_timeout(1400)
                check(f"{theme} Colibri in Setup Center", "colibri" in pg.inner_text("#modalCard").lower())
                pg.keyboard.press("Escape")
                pg.close()
            finally:
                proc.terminate()
        browser.close()
    if failures:
        print("FAILURES", len(failures))
        sys.exit(1)
    print("ALL CLOSE/COLIBRI CHECKS PASSED")

if __name__ == "__main__":
    main()
