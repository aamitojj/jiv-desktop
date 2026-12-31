"""Tests for Jiv v1.20.0 live interactive 3D logos, 3D icons, and Jarvis glassy nerves."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STATIC = ROOT / "jiv" / "static"


class Live3DTests(unittest.TestCase):
    def test_glb_and_local_three_assets(self):
        glb = STATIC / "models" / "jiv-emblem.glb"
        self.assertTrue(glb.is_file(), "jiv-emblem.glb missing")
        raw = glb.read_bytes()
        self.assertGreater(len(raw), 5000)
        self.assertEqual(raw[:4], b"glTF", "jiv-emblem.glb is not a valid binary glTF")

        three_dir = STATIC / "vendor" / "three"
        for name in ("three.module.min.js", "GLTFLoader.js", "BufferGeometryUtils.js", "LICENSE"):
            p = three_dir / name
            self.assertTrue(p.is_file(), f"missing {name}")
            self.assertGreater(p.stat().st_size, 500)
        self.assertIn("MIT License", (three_dir / "LICENSE").read_text("utf-8"))

        # No CDN references in our new code
        for fn in ("live3d.js", "live3d.css"):
            txt = (STATIC / fn).read_text("utf-8")
            self.assertNotIn("cdn.jsdelivr.net", txt)
            self.assertNotIn("unpkg.com", txt)
            self.assertNotIn("cdnjs.cloudflare.com", txt)

    def test_sprite_manifests_and_files(self):
        base_man = json.loads((STATIC / "icons3d" / "manifest.json").read_text("utf-8"))
        expected = set(base_man["icons"])
        self.assertGreaterEqual(len(expected), 59)

        for folder in ("icons3d-sprites", "icons3d-sprites-ivory", "icons3d-sprites-cyan"):
            d = STATIC / folder
            man_path = d / "manifest.json"
            self.assertTrue(man_path.is_file(), f"missing {man_path}")
            man = json.loads(man_path.read_text("utf-8"))
            self.assertEqual(man["frames"], 12)
            self.assertEqual(man["frameSize"], 48)
            self.assertEqual(set(man["icons"]), expected)
            for name in man["icons"]:
                sp = d / f"{name}.webp"
                self.assertTrue(sp.is_file(), f"missing sprite {sp}")
                self.assertGreater(sp.stat().st_size, 100)

    def test_fallback_reduce_effects_and_jarvis_nerves(self):
        html = (STATIC / "index.html").read_text("utf-8")
        css = (STATIC / "live3d.css").read_text("utf-8")
        js = (STATIC / "live3d.js").read_text("utf-8")
        upd = (STATIC / "updates.js").read_text("utf-8")

        # 3D logo slots in sidebar, boot splash, and About/Updates modal with static fallbacks
        self.assertIn('data-logo3d="sidebar"', html)
        self.assertIn('data-logo3d="boot"', html)
        self.assertIn('data-logo3d="about"', upd)
        self.assertIn('class="jlogo3d-fallback"', html)
        self.assertIn("live3d.css", html)
        self.assertIn("live3d.js", html)

        # Fallback & Reduce-effects & prefers-reduced-motion
        self.assertIn("webglcontextlost", js)
        self.assertIn("checkWebGL", js)
        self.assertIn("data-reduce-effects", css)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("prefers-reduced-motion", js)

        # Jarvis-only glassy 3D panels + technical nerves
        self.assertIn('[data-theme="jarvis"] #jarvisNerves', css)
        self.assertIn("backdrop-filter", css)
        self.assertIn("drawJarvisNerves", js)
        self.assertIn("jiv:orb-state", js)

    def test_server_serves_live3d_assets(self):
        os.environ["JIV_DATA_DIR"] = tempfile.mkdtemp(prefix="jiv-live3d-test-")
        from fastapi.testclient import TestClient
        from jiv import server as S
        c = TestClient(S.app, base_url="http://127.0.0.1:8765")
        for url in (
            "/static/models/jiv-emblem.glb",
            "/static/vendor/three/three.module.min.js",
            "/static/live3d.js",
            "/static/live3d.css",
            "/static/icons3d-sprites-ivory/bolt.webp",
            "/static/icons3d-sprites-cyan/manifest.json",
        ):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, f"GET {url} -> {r.status_code}")


if __name__ == "__main__":
    unittest.main()
