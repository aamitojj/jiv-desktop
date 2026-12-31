import os, sys, json, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

class DesktopLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["JIV_DATA_DIR"] = self.tmp.name
        import importlib
        from jiv import desktop
        importlib.reload(desktop)
        self.d = desktop

    def tearDown(self):
        self.tmp.cleanup()

    def test_log_writes_desktop_log_with_traceback(self):
        try:
            raise RuntimeError("clr exploded")
        except RuntimeError as e:
            self.d.log("native window failed: clr exploded", e)
        text = self.d.log_path().read_text("utf-8")
        self.assertIn("native window failed: clr exploded", text)
        self.assertIn("RuntimeError: clr exploded", text)
        self.assertIn("Traceback", text)
        self.assertEqual(self.d.log_path().name, "desktop.log")
        self.assertEqual(self.d.log_path().parent.name, "logs")

    def test_failed_import_records_reason(self):
        server = mock.Mock()
        with mock.patch.dict("sys.modules", {"webview": None}):
            self.assertFalse(self.d.run_window("http://127.0.0.1:8765/", server))
        self.assertIn("pywebview", self.d.STATUS["reason"])
        self.assertIn("Traceback", self.d.log_path().read_text("utf-8"))

    def test_choose_ui_defaults_to_window(self):
        d = self.d
        self.assertEqual(d.choose_ui(False, False, "window"), "window")
        self.assertEqual(d.choose_ui(False, False, None or "window"), "window")
        self.assertEqual(d.choose_ui(False, False, "browser"), "browser")

    def test_relaunch_does_not_keep_browser_flag(self):
        src = (ROOT / "run.py").read_text("utf-8")
        self.assertIn('if ui == "browser" and setting == "browser" and not a.window', src)
        self.assertNotIn('if ui == "browser" and (a.browser or setting == "browser")', src)
        self.assertIn("--window", src)
        self.assertIn("spawn_window_retry", src)

    def test_fallback_opens_browser_even_after_relaunch(self):
        src = (ROOT / "run.py").read_text("utf-8")
        self.assertIn('if not a.relaunched or desktop.STATUS.get("fallback")', src)

    def test_banner_markup_present(self):
        js = (ROOT / "jiv/static/desktop.js").read_text("utf-8")
        self.assertIn("Retry in app window", js)
        self.assertIn("Install WebView2", js)
        self.assertIn("/api/desktop/status", js)
        self.assertIn("/api/desktop/retry-window", js)

    def test_unblock_is_noop_off_windows(self):
        if sys.platform == "win32":
            self.skipTest("windows")
        self.assertEqual(self.d.unblock_windows_files(), 0)

    def test_vendor_backend_not_ignored(self):
        gi = (ROOT / ".gitignore").read_text("utf-8")
        self.assertIn("!vendor/**/*.pyd", gi)
        self.assertTrue((ROOT / "vendor/win32/_cffi_backend.cp312-win_amd64.pyd").exists())

    def test_status_endpoint_registered(self):
        src = (ROOT / "jiv/server.py").read_text("utf-8")
        self.assertIn('/api/desktop/status', src)
        self.assertIn('/api/desktop/retry-window', src)
        self.assertIn('/api/desktop/install-webview2', src)

if __name__ == "__main__":
    unittest.main()
