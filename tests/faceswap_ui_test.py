"""Playwright UI verification & screenshots for Jiv 1.13.0 Face Swap section."""
import os, socket, subprocess, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path("/workspace/jiv-faceswap-shots")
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

        # 1. Setup Center showing Face Swap Engine & Enhancer components
        pg.goto(f"http://127.0.0.1:{PORT}/#setup", wait_until="networkidle")
        pg.wait_for_selector("#scInstRec", timeout=10000)
        pg.wait_for_timeout(1200)
        assert pg.locator(".sc-chk[data-id='faceswap_engine']").count() == 1
        assert pg.locator(".sc-chk[data-id='faceswap_enhancer']").count() == 1
        pg.locator(".sc-chk[data-id='faceswap_engine']").scroll_into_view_if_needed()
        pg.screenshot(path=str(OUT / "01-setup-center-faceswap.png"))

        # 2. Open Images & Video -> click Face Swap tab (normal mode)
        pg.click("#scOpenMedia")
        pg.wait_for_selector("button.md-tab[data-mode='faceswap']", timeout=10000)
        pg.click("button.md-tab[data-mode='faceswap']")
        pg.wait_for_selector("#fsPanel", timeout=10000)
        pg.wait_for_timeout(300)
        assert pg.locator("#fsWebcamBtn").is_visible()
        assert pg.locator("#fsConsent").is_visible()
        assert pg.locator("#fsPreviewBtn").is_visible()
        assert pg.locator("#fsRunBtn").is_visible()
        pg.screenshot(path=str(OUT / "02-faceswap-tab.png"))

        # 3. Upload source & target photos, try Swap without consent -> consent blocked
        src_img = Path("/workspace/jiv-safety-121/adult.jpg")
        tgt_img = Path("/workspace/jiv-safety-121/adult2.jpg")
        if src_img.exists() and tgt_img.exists():
            pg.set_input_files("#fsSrcFile", str(src_img))
            pg.wait_for_timeout(500)
            pg.set_input_files("#fsTgtFile", str(tgt_img))
            pg.wait_for_timeout(500)
            pg.click("#fsRunBtn")
            pg.wait_for_selector("#fsMsg .md-err", timeout=10000)
            err_txt = pg.locator("#fsMsg .md-err").inner_text()
            assert "consent" in err_txt.lower(), err_txt
            pg.locator("#fsPanel").scroll_into_view_if_needed()
            pg.screenshot(path=str(OUT / "03-faceswap-consent-required.png"))

        # 4. Enable 18+ Adult Studio and toggle it ON -> Face Swap tab MUST be completely hidden
        pg.evaluate("() => api('/api/adult/enable', {method:'POST', body:{confirm_18:true, fictional_adults_only:true}})")
        pg.evaluate("window.openMedia()")
        pg.wait_for_selector("#mdAdult", timeout=10000)
        pg.check("#mdAdult")
        pg.wait_for_timeout(300)
        assert pg.locator("button.md-tab[data-mode='faceswap']").count() == 0, "Face Swap tab must be hidden in Adult Studio"
        assert pg.locator("#fsPanel").count() == 0
        pg.screenshot(path=str(OUT / "04-adult-studio-no-faceswap.png"))

        br.close()
    errors = [e for e in errors if "400 (Bad Request)" not in e]
    assert not errors, f"Browser errors: {errors}"
    print("FACESWAP PLAYWRIGHT UI TEST PASSED — 4 screenshots saved to", OUT)
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
