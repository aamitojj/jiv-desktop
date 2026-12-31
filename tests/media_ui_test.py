"""Playwright UI verification & screenshots for Jiv 1.12.0 Setup Center and Images & Video."""
import os, socket, subprocess, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path("/workspace/jiv-media-shots")
OUT.mkdir(parents=True, exist_ok=True)

s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
env = os.environ.copy()
env["JIV_DATA_DIR"] = str(OUT / "_test_data")
Path(env["JIV_DATA_DIR"]).mkdir(parents=True, exist_ok=True)

proc = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "jiv.server:app", "--host", "127.0.0.1", "--port", str(PORT)],
    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
)
try:
    for _ in range(40):
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=0.3):
                break
        except OSError:
            time.sleep(0.25)

    errors = []
    with sync_playwright() as p:
        br = p.chromium.launch()
        pg = br.new_page(viewport={"width": 1360, "height": 900})
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)

        pg.goto(f"http://127.0.0.1:{PORT}/#setup", wait_until="networkidle")
        # 1. Setup Center (auto-opened via #setup hash, matching JivSetup.exe --setup)
        pg.wait_for_selector("#scInstRec", timeout=10000)
        pg.wait_for_timeout(2000)
        pg.screenshot(path=str(OUT / "01-setup-center.png"))

        # 2. Images & Video
        pg.click("#scOpenMedia")
        pg.wait_for_selector("#mdGo", timeout=10000)
        pg.wait_for_timeout(2000)
        pg.screenshot(path=str(OUT / "02-images-video.png"))

        # 3. Hard-limit block in UI
        pg.fill("#mdPrompt", "photo of Taylor Swift on stage")
        pg.click("#mdGo")
        pg.wait_for_selector("#mdMsg .md-err", timeout=10000)
        err_txt = pg.locator("#mdMsg .md-err").inner_text()
        assert "real" in err_txt.lower() or "identifiable" in err_txt.lower() or "blocked" in err_txt.lower(), err_txt
        pg.screenshot(path=str(OUT / "03-hard-limit-blocked.png"))

        # 4. Enable 18+ Adult Studio via config API and verify input-image tabs are disabled
        pg.evaluate("() => api('/api/adult/enable', {method:'POST', body:{confirm_18:true, fictional_adults_only:true}})")
        pg.evaluate("window.openMedia()")
        pg.wait_for_selector("#mdAdult", timeout=10000)
        pg.check("#mdAdult")
        pg.wait_for_timeout(250)
        assert pg.locator("button.md-tab[data-mode='img2img']").is_disabled()
        assert pg.locator("button.md-tab[data-mode='img2vid']").is_disabled()
        assert pg.locator("button.md-tab[data-mode='upscale']").is_disabled()
        pg.screenshot(path=str(OUT / "04-adult-studio-no-img-input.png"))

        # 5. Adult mode fails closed without the local classifier; the install button starts the safety install.
        pg.wait_for_selector(".md-safety-notice .md-install-safety", timeout=10000)
        pg.fill("#mdPrompt", "fictional adult fantasy sorceress in candlelit castle, oil painting")
        pg.click("#mdGo")
        pg.wait_for_selector("#mdMsg .md-install-safety", timeout=10000)
        assert "Install safety check" in pg.locator("#mdMsg").inner_text()
        pg.screenshot(path=str(OUT / "05-safety-check-required-1.12.1.png"))
        clicked = []
        def fake_install(route):
            clicked.append(route.request.url)
            route.fulfill(status=200, content_type="application/json",
                          body='{"ok": false, "error": "Mocked install stopped"}')
        pg.route("**/api/setup/center/safety", fake_install)
        pg.locator("#mdMsg .md-install-safety").click()
        pg.wait_for_selector("#dvOverlay [data-dv-next]", timeout=10000)
        assert len(clicked) == 0
        pg.click("#dvOverlay [data-dv-next]")
        pg.wait_for_selector("#dvOverlay [data-dv-confirm]", timeout=10000)
        pg.click("#dvOverlay [data-dv-confirm]")
        pg.wait_for_function("() => document.querySelector('#mdMsg .md-safety-status').textContent.includes('Mocked install stopped')")
        assert len(clicked) == 1
        pg.unroute("**/api/setup/center/safety")
        pg.click("#mdToSetup")
        pg.wait_for_selector("#scSafety", timeout=10000)
        assert pg.locator(".sc-chk[data-id='safety_classifier']").is_checked()

        br.close()
    errors = [e for e in errors if "400 (Bad Request)" not in e]
    assert not errors, f"Browser errors: {errors}"
    print("PLAYWRIGHT UI TEST PASSED — 4 screenshots saved to", OUT)
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
