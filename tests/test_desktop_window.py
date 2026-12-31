import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
"""Launcher choice, single-instance lock, settings validation and external-link policy."""
import os, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent

class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["JIV_DATA_DIR"] = self.tmp.name
        import importlib
        from jiv import desktop
        importlib.reload(desktop)
        self.desktop = desktop

    def tearDown(self):
        self.tmp.cleanup()

    def test_launcher_picks_window_or_fallback(self):
        d = self.desktop
        self.assertEqual(d.choose_ui(False, False, "window"), "window")
        self.assertEqual(d.choose_ui(False, False, "browser"), "browser")
        self.assertEqual(d.choose_ui(False, True, "window"), "browser")
        self.assertEqual(d.choose_ui(True, False, "window"), "none")
        self.assertEqual(d.choose_ui(False, False, "window", webview_available=False), "browser")

    def test_single_instance_lock(self):
        a = self.desktop.InstanceLock()
        b = self.desktop.InstanceLock()
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()

    def test_external_link_policy(self):
        d = self.desktop
        local = "http://127.0.0.1:8765"
        self.assertFalse(d.external_url("http://127.0.0.1:8765/static/app.js", local))
        self.assertTrue(d.external_url("https://github.com/aamitojj/jiv-desktop", local))
        self.assertTrue(d.external_url("https://ollama.com/download", local))
        self.assertFalse(d.external_url("/static/icon.png", local))

    def test_geometry_minimum(self):
        self.desktop.save_geometry(100, 100, 10, 20)
        g = self.desktop.load_geometry()
        self.assertGreaterEqual(g["width"], 820)
        self.assertGreaterEqual(g["height"], 560)

    def test_settings_accept_only_known_values(self):
        src = (ROOT / "jiv/server.py").read_text(encoding="utf-8")
        self.assertIn('d.get("icon_style") not in ("3d", "line")', src)
        self.assertIn('d.get("open_in") not in ("window", "browser")', src)

    def test_mocked_webview_failure_falls_back(self):
        d = self.desktop
        server = mock.Mock()
        with mock.patch.dict("sys.modules", {"webview": None}):
            # import webview fails when module is None
            self.assertFalse(d.run_window("http://127.0.0.1:8765/", server))

if __name__ == "__main__":
    unittest.main()
