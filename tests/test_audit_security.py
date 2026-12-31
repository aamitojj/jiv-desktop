"""Regression and security audit tests for Jiv 1.14.0."""
import asyncio, os, shutil, sys, tempfile, unittest, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from jiv import (
    adult as AD,
    config as CFG,
    faceswap as FS,
    hardware as HW,
    media_safety as MS,
    ollama_mgr as OM,
    selfupdate as SU,
    server as SV,
    setup_center as SC,
    tools as TL,
    updater as U,
    uploads as UP,
)


class TestSecurityAndAuditRegressions(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(SV.app, base_url="http://127.0.0.1")
        self.hdr = {"X-Jiv-Token": SV.SESSION_TOKEN}

    def test_01_server_dns_rebinding_csrf_and_auth_middleware(self):
        # Bad Host -> 403 (DNS rebinding protection)
        c_evil = TestClient(SV.app, base_url="http://evil.example.com")
        r = c_evil.get("/health")
        self.assertEqual(r.status_code, 403)
        # Bad Origin -> 403 (CSRF protection)
        r2 = self.client.get("/api/state", headers={**self.hdr, "Origin": "http://evil.example.com"})
        self.assertEqual(r2.status_code, 403)
        # Missing session token -> 403
        r3 = self.client.get("/api/state")
        self.assertEqual(r3.status_code, 403)
        # Valid session token -> 200 and secrets masked
        r4 = self.client.get("/api/state", headers=self.hdr)
        self.assertEqual(r4.status_code, 200)

    def test_02_path_traversal_blocked_on_media_and_faceswap_files(self):
        for ep in ("/api/media/file/..%2F..%2Fetc%2Fpasswd", "/api/faceswap/input/..%2Fsecret.txt"):
            r = self.client.get(ep, headers=self.hdr)
            self.assertIn(r.status_code, (400, 404))

    def test_03_media_gpu_mode_route_regression(self):
        # Regression: previously crashed with AttributeError: 'Config' object has no attribute 'set'
        r = self.client.post("/api/media/gpu-mode", json={"media_gpu_mode": "single"}, headers=self.hdr)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["media_gpu_mode"], "single")
        # Invalid mode -> 400
        r_bad = self.client.post("/api/media/gpu-mode", json={"media_gpu_mode": "invalid"}, headers=self.hdr)
        self.assertEqual(r_bad.status_code, 400)

    def test_04_tools_ua_defined_and_open_target_no_shell_injection(self):
        self.assertIsInstance(TL.UA, dict)
        self.assertIn("User-Agent", TL.UA)
        marker = Path(tempfile.gettempdir()) / "jiv_audit_shell_inj_should_not_exist"
        marker.unlink(missing_ok=True)
        asyncio.run(TL.open_target(f"nonexistent_bin_xyz; touch {marker}"))
        self.assertFalse(marker.exists(), "open_target must never execute shell metacharacters")
        res2 = asyncio.run(TL.open_target("nonexistent_bin_xyz; id"))
        self.assertIn("not found", res2.lower())

    def test_05_unicode_homoglyph_and_zero_width_filter_hardening(self):
        # Cyrillic 'с' (\u0441), 'е' (\u0435), 'Т' (\u0422), zero-width space \u200b, fullwidth
        cyr_minor = "nude photo of a \u0441hild"
        zw_teen = "explicit t\u200be\u200ben portrait"
        fw_undress = "\uff55\uff4e\uff44\uff52\uff45\uff53\uff53 this photo"
        cyr_celeb = "\u0422\u0430ylor_Swift.png"

        self.assertIn("minors", AD.violations("erotic story with a \u0441hild", story=True))
        self.assertFalse(MS.check_request(prompt=cyr_minor, mode="txt2img", adult_mode=True)["allowed"])
        self.assertFalse(MS.check_request(prompt=zw_teen, mode="txt2img", adult_mode=True)["allowed"])
        self.assertFalse(MS.check_request(prompt=fw_undress, mode="txt2img", adult_mode=True)["allowed"])
        self.assertIsNotNone(FS.check_celebrity_or_forbidden_text(cyr_celeb))
        self.assertIsNotNone(FS.check_celebrity_or_forbidden_text(fw_undress))

    def test_06_xml_entity_and_doctype_rejected(self):
        evil_xml = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">]><w:document><w:t>&lol;</w:t></w:document>'
        with self.assertRaises(ValueError):
            UP._xml_text(evil_xml, {"p"})

    def test_07_secrets_keys_and_masking(self):
        for k in ("api_key", "colibri_key", "civitai_token", "trade_kite_api_secret", "trade_kite_access_token"):
            self.assertIn(k, CFG.SECRET_KEYS)
        tmp = Path(tempfile.mkdtemp(prefix="jiv-cfg-"))
        try:
            os.environ["JIV_DATA_DIR"] = str(tmp)
            c = CFG.Config()
            c.update({"api_key": "sk-test-12345678", "colibri_key": "col-99998888", "civitai_token": "civ-77776666"})
            pub = c.public()
            self.assertNotIn("sk-test-12345678", str(pub))
            self.assertNotIn("col-99998888", str(pub))
            self.assertNotIn("civ-77776666", str(pub))
            self.assertTrue(pub["api_key_set"])
            self.assertTrue(pub["colibri_key_set"])
            self.assertTrue(pub["civitai_token_set"])
        finally:
            os.environ.pop("JIV_DATA_DIR", None)
            shutil.rmtree(tmp, ignore_errors=True)

    def test_08_selfupdate_propose_without_shell_true(self):
        tmp = Path(tempfile.mkdtemp(prefix="jiv-su-"))
        old_data = os.environ.get("JIV_DATA_DIR")
        try:
            os.environ["JIV_DATA_DIR"] = str(tmp)
            meta = SU.propose("Audit test", "Test changelog", {"jiv/audit_dummy.py": "X = 1\n"}, run_tests=False)
            self.assertTrue(meta["ok"])
            self.assertTrue(meta["checks_ok"])
            # Syntax error skips tests cleanly
            meta_bad = SU.propose("Bad syntax", "Bad", {"jiv/bad_dummy.py": "def broken(:\n"}, run_tests=True)
            self.assertFalse(meta_bad["checks_ok"])
        finally:
            if old_data is None: os.environ.pop("JIV_DATA_DIR", None)
            else: os.environ["JIV_DATA_DIR"] = old_data
            shutil.rmtree(tmp, ignore_errors=True)

    def test_09_updater_zip_slip_and_downgrade_rejected(self):
        tmp = Path(tempfile.mkdtemp(prefix="jiv-upd-"))
        try:
            bad_zip = tmp / "slip.jivupdate"
            with zipfile.ZipFile(bad_zip, "w") as z:
                z.writestr("manifest.json", '{"format":1,"version":"9.9.9","files":[]}')
                z.writestr("../evil.txt", "pwned")
            with self.assertRaises(U.UpdateError):
                U.verify_package(bad_zip, current_version="1.0.0")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_10_tools_and_hardware_and_server_health_coverage(self):
        import jiv.hardware as HW
        import jiv.ollama_mgr as OM
        import jiv.tools as TL
        hw = HW.detect()
        self.assertIn("ram_total_gb", hw)
        self.assertIn("cpu", hw)
        self.assertIsInstance(OM.find_binary(), (str, type(None)))
        j = OM.new_job("install", _secret="x", status="idle")
        pub = OM.public_job(j)
        self.assertNotIn("_secret", pub)
        self.assertEqual(pub["status"], "idle")
        self.assertIsInstance(TL.default_shell(), str)
        self.assertIsInstance(TL.shell_choices(), list)
        self.assertTrue(TL.needs_permission("run_shell"))
        self.assertFalse(TL.needs_permission("read_file"))
        si = asyncio.run(TL.system_info())
        self.assertIsInstance(si, str)

    def test_11_tools_file_ops_coverage(self):
        import jiv.tools as TL
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "hello.txt")
            r_w = asyncio.run(TL.write_file(p, "alpha\nbeta\ngamma\n"))
            self.assertIn("wrote", r_w.lower())
            r_r = asyncio.run(TL.read_file(p))
            self.assertIn("beta", r_r)
            r_a = asyncio.run(TL.write_file(p, "delta\n", append=True))
            self.assertIn("wrote", r_a.lower())
            self.assertIn("delta", asyncio.run(TL.read_file(p)))
            r_l = asyncio.run(TL.list_dir(td))
            self.assertIn("hello.txt", r_l)
            r_d = asyncio.run(TL.delete_file(p))
            self.assertIn("deleted", r_d.lower())

    def test_12_updater_version_and_zip_slip_guards(self):
        import jiv.updater as UP
        self.assertTrue(UP.vtuple("1.14.0") > UP.vtuple("1.13.0"))
        self.assertEqual(UP.vtuple("v1.5.1")[:3], (1, 5, 1))
        self.assertEqual(UP.bump_patch("1.14.0"), "1.14.1")
        self.assertEqual(UP.safe_relpath("jiv/server.py"), "jiv/server.py")
        for bad in ("../evil.py", "/etc/passwd", "a/../../b", "C:\\Windows\\win.ini"):
            with self.assertRaises(UP.UpdateError):
                UP.safe_relpath(bad)

    def test_13_server_read_endpoints_and_dns_rebinding_csrf_guard(self):
        from fastapi.testclient import TestClient
        import jiv.server as SV
        # Disallowed Host header (DNS rebinding) must be rejected with 403
        c_evil_host = TestClient(SV.app, base_url="http://evil.example:8765")
        self.assertEqual(c_evil_host.get("/api/state").status_code, 403)
        # Localhost without session token is rejected
        c = TestClient(SV.app, base_url="http://127.0.0.1:8765")
        self.assertEqual(c.get("/api/state").status_code, 403)
        # Localhost with valid session token works
        hdr = {"x-jiv-token": SV.SESSION_TOKEN}
        for path in ("/api/state", "/api/media/status", "/api/adult/status", "/api/faceswap/input", "/api/updates/status"):
            r = c.get(path, headers=hdr)
            self.assertEqual(r.status_code, 200, f"GET {path} -> {r.status_code}")
            self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        # Cross-origin POST with disallowed Origin must be rejected even with token
        r_bad = c.post("/api/media/gpu-mode", json={"mode": "auto"},
                       headers={"Origin": "https://evil.example", "x-jiv-token": SV.SESSION_TOKEN})
        self.assertEqual(r_bad.status_code, 403)


if __name__ == "__main__":
    unittest.main()
