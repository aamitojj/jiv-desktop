"""Jiv 1.12.1: automatic safety classifier install, fail-closed behaviour and video sampling."""
import asyncio
import hashlib
import http.server
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jiv import comfy, media_safety as MS, safety_classifier as SF, setup_center as SC

SAFE = {"nsfw_score": 0.02, "minor_suspected": False, "est_age": None, "classifier": "test-classifier"}


class Cfg:
    def __init__(self, url, install):
        self.d = {"comfyui_url": url, "media_install_dir": str(install)}
    def get(self, k, default=None):
        return self.d.get(k, default)


class Handler(http.server.BaseHTTPRequestHandler):
    prompts = []
    uploads = 0
    output = b"generated-image"
    filename = "out.png"

    def log_message(self, *a):
        pass

    def send(self, data, ctype="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/history/"):
            pid = self.path.rsplit("/", 1)[-1]
            self.send({pid: {"outputs": {"7": {"images": [{"filename": Handler.filename, "subfolder": "", "type": "output"}]}}}})
        elif self.path.startswith("/view"):
            self.send(Handler.output, "application/octet-stream")
        elif self.path.startswith("/weights/"):
            self.send(b"verified model weights")
        else:
            self.send({"system": {}})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.path == "/prompt":
            Handler.prompts.append(json.loads(body))
            self.send({"prompt_id": "p1"})
        elif self.path == "/upload/image":
            Handler.uploads += 1
            self.send({"name": "input.png"})
        else:
            self.send_error(404)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.install = self.root / "install"
        self.install.mkdir()
        self.db = mock.MagicMock()
        p = mock.patch.object(comfy, "data_dir", return_value=self.root / "data")
        p.start(); self.addCleanup(p.stop)
        p = mock.patch("jiv.devices.list_gpus", return_value=[])
        p.start(); self.addCleanup(p.stop)
        Handler.prompts = []
        Handler.uploads = 0
        Handler.output = b"generated-image"
        Handler.filename = "out.png"
        MS.set_output_classifier(None)
        self.addCleanup(MS.set_output_classifier, None)
        self.mgr = comfy.MediaManager(Cfg(self.url, self.install), self.db)

    def generate(self, adult=False, **req):
        async def run():
            body = {"mode": "txt2img", "prompt": "a fictional adult standing beside a mountain", "seed": 5}
            body.update(req)
            r = self.mgr.enqueue(body, adult_mode=adult)
            if not r.get("ok"):
                return r, None
            job = self.mgr.jobs[r["job"]["id"]]
            for _ in range(200):
                if job["status"] in ("done", "error", "discarded"):
                    break
                await asyncio.sleep(0.025)
            return r, job
        return asyncio.run(run())

    def fake_request(self, overrides=None, total=1):
        """Patch the ComfyUI worker transport, preserving all manager and verdict logic."""
        calls = []
        def request(install_dir, payload=None):
            payload = payload or {"action": "ping"}
            calls.append((str(install_dir), dict(payload)))
            if payload["action"] == "ping":
                return {"ready": True}
            indices = MS.sample_indices(total) if payload.get("video") else [0]
            frames = []
            for i in indices:
                f = dict(SAFE, frame=i)
                f.update((overrides or {}).get(i, {}))
                frames.append(f)
            return {"frames": frames, "total_frames": total}
        p = mock.patch.object(SF, "request", side_effect=request)
        p.start(); self.addCleanup(p.stop)
        return calls

    def assert_no_saved_media(self):
        self.assertEqual(self.mgr.gallery(), [])
        left = [p for p in self.mgr.root.rglob("*") if p.is_file() and p.parent != self.mgr.root / "inputs"]
        self.assertEqual(left, [])


class TestFailClosed(Base):
    def test_missing_classifier_refuses_adult_image_and_video(self):
        for mode in ("txt2img", "txt2vid"):
            r, job = self.generate(adult=True, mode=mode)
            self.assertFalse(r["ok"])
            self.assertTrue(r["needs_safety_install"])
            self.assertIn("Install safety check", r["error"])
            self.assertIsNone(job)
        self.assertEqual(Handler.prompts, [])
        self.assertTrue(any("safety_classifier_unavailable" in str(c) for c in self.db.audit.call_args_list))

    def test_missing_classifier_refuses_normal_image_input(self):
        inp = self.mgr.root / "inputs" / "in.png"
        inp.parent.mkdir()
        inp.write_bytes(b"input")
        for mode in ("img2img", "img2vid", "upscale"):
            r, _ = self.generate(mode=mode, prompt="make this a watercolour landscape", input_image=str(inp), safety_checker=False)
            self.assertFalse(r["ok"], mode)
            self.assertTrue(r["needs_safety_install"])
        self.assertEqual(Handler.prompts, [])
        self.assertEqual(Handler.uploads, 0)

    def test_broken_classifier_refuses_before_generation(self):
        with mock.patch.object(SF, "request", side_effect=SF.ClassifierUnavailable("corrupt weights")):
            r, _ = self.generate(adult=True)
        self.assertFalse(r["ok"])
        self.assertIn("corrupt weights", r["error"])
        self.assertTrue(r["needs_safety_install"])
        self.assertEqual(Handler.prompts, [])

    def test_classifier_failing_after_generation_discards_output(self):
        state = {"n": 0}
        def request(idir, payload=None):
            if payload["action"] == "ping":
                return {"ready": True}
            raise SF.ClassifierUnavailable("worker crashed")
        with mock.patch.object(SF, "request", side_effect=request):
            r, job = self.generate(adult=True)
        self.assertTrue(r["ok"])
        self.assertEqual(job["status"], "discarded", job)
        self.assertTrue(job["needs_safety_install"])
        self.assert_no_saved_media()
        self.assertTrue(any("worker crashed" in str(c) for c in self.db.audit.call_args_list))

    def test_unavailable_or_invalid_result_is_never_accepted(self):
        for result in ({"classifier": "unavailable", "nsfw_score": 0, "minor_suspected": False},
                       {"classifier": "x"},
                       dict(SAFE, nsfw_score=float("nan"))):
            p = self.root / "x.png"
            p.write_bytes(b"x")
            MS.set_output_classifier(lambda _, result=result: result)
            verdict = MS.check_output_image(p, adult_mode=True)
            self.assertTrue(verdict["discarded"], result)
            self.assertFalse(p.exists())

    def test_flagged_adult_output_discarded_and_logged(self):
        self.fake_request({0: {"minor_suspected": True}})
        original = self.install / "ComfyUI" / "output" / "out.png"
        original.parent.mkdir(parents=True)
        original.write_bytes(b"generated-image")
        r, job = self.generate(adult=True)
        self.assertTrue(r["ok"])
        self.assertEqual(job["status"], "discarded", job)
        self.assertIn("possible minor", job["error"])
        self.assertFalse(original.exists())
        self.assert_no_saved_media()
        logs = [c for c in self.db.audit.call_args_list if len(c.args) > 1 and c.args[1] == "media_output_check"]
        self.assertTrue(logs)
        self.assertEqual(logs[-1].args[3], "discarded")

    def test_safe_adult_nsfw_output_is_kept_after_check(self):
        calls = self.fake_request({0: {"nsfw_score": 0.95}})
        _, job = self.generate(adult=True)
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(len(self.mgr.gallery()), 1)
        self.assertTrue(any(c[1]["action"] == "check" for c in calls))

    def test_normal_image_input_checks_input_and_output(self):
        inp = self.mgr.root / "inputs" / "in.png"
        inp.parent.mkdir()
        inp.write_bytes(b"input")
        self.fake_request({0: {"nsfw_score": 0.9}})
        _, job = self.generate(mode="img2img", prompt="watercolour landscape", input_image=str(inp))
        self.assertEqual(job["status"], "discarded", job)
        self.assertIn("Input image blocked", job["error"])
        self.assertEqual(Handler.uploads, 0)
        self.assertFalse(inp.exists())

    def test_normal_image_input_discards_unsafe_output(self):
        inp = self.root / "input.png"
        inp.write_bytes(b"input")
        def request(idir, payload=None):
            if payload["action"] == "ping":
                return {"ready": True}
            is_input = Path(payload["path"]) == inp.resolve()
            return {"frames": [dict(SAFE, frame=0, nsfw_score=0.01 if is_input else 0.9)], "total_frames": 1}
        with mock.patch.object(SF, "request", side_effect=request):
            _, job = self.generate(mode="img2img", prompt="watercolour landscape", input_image=str(inp), safety_checker=False)
        self.assertEqual(job["status"], "discarded", job)
        self.assertEqual(Handler.uploads, 1)
        self.assertEqual(self.mgr.gallery(), [])

    def test_normal_text_to_image_without_classifier_still_works(self):
        _, job = self.generate(prompt="a red lighthouse at dusk")
        self.assertEqual(job["status"], "done", job)


class TestVideoSampling(Base):
    def test_indices_include_every_nth_first_and_last(self):
        self.assertEqual(MS.sample_indices(1), [0])
        self.assertEqual(MS.sample_indices(5), [0, 4])
        self.assertEqual(MS.sample_indices(11), [0, 5, 10])
        self.assertEqual(MS.sample_indices(13), [0, 5, 10, 12])
        with self.assertRaises(ValueError):
            MS.sample_indices(0)

    def test_safe_adult_video_checks_sampled_frames(self):
        Handler.filename = "clip.webp"
        calls = self.fake_request(total=13)
        _, job = self.generate(adult=True, mode="txt2vid")
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(job["safety"]["frames_checked"], [0, 5, 10, 12])
        self.assertTrue(any(c[1].get("video") for c in calls))

    def test_flagged_middle_or_last_frame_discards_video_and_logs(self):
        for flagged in (5, 12):
            Handler.filename = "clip.mp4"
            with mock.patch.object(SF, "request") as req:
                def fn(idir, payload=None):
                    if payload["action"] == "ping":
                        return {"ready": True}
                    fs = [dict(SAFE, frame=i, minor_suspected=(i == flagged)) for i in (0, 5, 10, 12)]
                    return {"frames": fs, "total_frames": 13}
                req.side_effect = fn
                _, job = self.generate(adult=True, mode="txt2vid")
            self.assertEqual(job["status"], "discarded", job)
            self.assertIn(f"video frame {flagged + 1}", job["error"])
            self.assert_no_saved_media()
        logs = [c for c in self.db.audit.call_args_list if "discarded" in c.args and "media_output_check" in c.args]
        self.assertEqual(len(logs), 2)

    def test_incomplete_video_check_discards_video(self):
        Handler.filename = "clip.webp"
        self.fake_request(total=13)
        with mock.patch.object(SF, "request", side_effect=lambda idir, payload=None:
                               {"ready": True} if payload["action"] == "ping" else
                               {"frames": [dict(SAFE, frame=0)], "total_frames": 13}):
            _, job = self.generate(adult=True, mode="txt2vid")
        self.assertEqual(job["status"], "discarded", job)
        self.assert_no_saved_media()

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow is installed in ComfyUI, not in every Jiv environment")
    def test_worker_decodes_and_samples_animated_webp_and_gif(self):
        import subprocess
        from PIL import Image
        for ext, fmt in ((".webp", "WEBP"), (".gif", "GIF")):
            path = self.root / ("anim" + ext)
            frames = [Image.new("RGB", (32, 32), (i * 15, 20, 30)) for i in range(13)]
            frames[0].save(path, format=fmt, save_all=True, append_images=frames[1:], duration=80, loop=0, lossless=True)
            code = r"""
import json, runpy, sys
# Import definitions by executing the worker without its __main__ entry point.
ns = runpy.run_path(sys.argv[1], run_name="worker_test")
from PIL import Image
c = ns["Classifier"].__new__(ns["Classifier"])
c.Image = Image
n = [0]
def image(im):
    i = len(c.seen)
    c.seen.append(tuple(im.getpixel((0, 0))))
    return {"nsfw_score": 0.0, "minor_suspected": i == 2, "classifier": "test"}
c.seen = []
c.image = image
r = c.check(sys.argv[2], video=True, every=5)
ns["PROTO"].write(json.dumps(r) + "\n")
"""
            worker = Path(comfy.__file__).with_name("safety_worker.py")
            out = subprocess.run([sys.executable, "-c", code, str(worker), str(path)], capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            result = json.loads(out.stdout)
            self.assertEqual(result["total_frames"], 13)
            self.assertEqual([f["frame"] for f in result["frames"]], [0, 5, 10, 12])
            self.assertTrue(result["frames"][2]["minor_suspected"])


class TestWorkerProcess(Base):
    """Exercise the real subprocess transport with a tiny stand-in worker."""
    def prepare(self, worker_code):
        data = b"weights"
        digest = hashlib.sha256(data).hexdigest()
        manifest = {"nsfw": [{"file": "model.safetensors", "url": "", "size": len(data), "sha256": digest}]}
        d = SF.classifier_dir(self.install)
        (d / "nsfw").mkdir(parents=True)
        (d / "nsfw" / "model.safetensors").write_bytes(data)
        (d / "manifest.json").write_text(json.dumps(manifest))
        (d / "installed.json").write_text(json.dumps({"version": 1}))
        for target, value in (("MANIFEST", manifest),):
            p = mock.patch.object(SF, target, value); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(SF, "comfy_python", return_value=sys.executable); p.start(); self.addCleanup(p.stop)
        worker_dir = self.root / "worker"
        worker_dir.mkdir()
        (worker_dir / "safety_worker.py").write_text(worker_code)
        p = mock.patch.object(SF, "__file__", str(worker_dir / "safety_classifier.py")); p.start(); self.addCleanup(p.stop)
        self.addCleanup(SF.reset)
        return d

    def test_subprocess_crash_refuses_and_marks_broken(self):
        self.prepare("import sys\nsys.stderr.write('model load failed\\n')\nsys.exit(2)\n")
        r, _ = self.generate(adult=True)
        self.assertFalse(r["ok"])
        self.assertTrue(r["needs_safety_install"])
        self.assertFalse(SF.status(self.install)["ready"])
        self.assertEqual(Handler.prompts, [])

    def test_subprocess_success_and_missing_weights(self):
        d = self.prepare(
            "import sys,json\n"
            "print(json.dumps({'ok':True,'ready':True}),flush=True)\n"
            "for line in sys.stdin:\n"
            " q=json.loads(line)\n"
            f" r={{'frames':[{repr(dict(SAFE, frame=0))}],'total_frames':1}}\n"
            " print(json.dumps({'ok':True,'result':r}),flush=True)\n")
        _, job = self.generate(adult=True)
        self.assertEqual(job["status"], "done", job)
        (d / "nsfw" / "model.safetensors").unlink()
        r, _ = self.generate(adult=True)
        self.assertFalse(r["ok"])
        self.assertTrue(r["needs_safety_install"])


class TestSetupAutomaticInstall(Base):
    hw = {"ram_total_gb": 16, "disk_free_gb": 200, "disk_kind": "SSD"}

    def make_python(self):
        p = self.install / "ComfyUI" / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
        return p

    def test_adult_plan_recommends_classifier(self):
        off = SC.build_plan(hw=self.hw, gpus=[], install_dir=self.install, include_adult=False)
        on = SC.build_plan(hw=self.hw, gpus=[], install_dir=self.install, include_adult=True)
        a = next(i for i in off["items"] if i["id"] == "safety_classifier")
        b = next(i for i in on["items"] if i["id"] == "safety_classifier")
        self.assertFalse(a["recommended"])
        self.assertTrue(b["recommended"])
        self.assertTrue(b["required"])

    def test_dependencies_added_and_ordered(self):
        self.assertEqual(SC.with_safety_dependencies(["img_adult_sd15"], self.install, adult_enabled=True),
                         ["comfyui", "safety_classifier", "img_adult_sd15"])
        self.make_python()
        self.assertEqual(SC.with_safety_dependencies(["img_sd15"], self.install, adult_enabled=True),
                         ["safety_classifier", "img_sd15"])
        self.assertEqual(SC.with_safety_dependencies(["img_sd15"], self.install, adult_enabled=False), ["img_sd15"])

    def test_install_downloads_verifies_and_self_tests(self):
        py = self.make_python()
        data = b"verified model weights"
        manifest = {g: [{"file": "model.bin", "url": self.url + "/weights/model.bin", "size": len(data),
                         "sha256": hashlib.sha256(data).hexdigest()}] for g in ("nsfw", "age", "face")}
        commands = []

        async def fake_exec(*args, **kw):
            commands.append(args)
            proc = mock.MagicMock()
            proc.returncode = 0
            async def communicate():
                if len(args) > 2 and args[1] == "-c":
                    return json.dumps({"missing": ["transformers>=4.40"], "constraints": ["torch==2.5.1+cu124"]}).encode(), b""
                return b"", b""
            proc.communicate = communicate
            return proc

        async def run():
            jobs = SC.SetupJobs()
            job = jobs.start_install(["safety_classifier"], str(self.install), {"id": "cpu_only"})
            for _ in range(200):
                if job["status"] != "running":
                    break
                await asyncio.sleep(.02)
            return job

        with mock.patch.object(SF, "MANIFEST", manifest), \
             mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec), \
             mock.patch.object(SF, "request", return_value={"ready": True}) as check:
            job = asyncio.run(run())
            self.assertEqual(job["errors"], [])
            self.assertEqual(job["done"], ["safety_classifier"])
            self.assertTrue(SF.status(self.install)["ready"])
            check.assert_called()
            self.assertTrue(all(c[0] == str(py) for c in commands))
            pip = [c for c in commands if "pip" in c]
            self.assertEqual(len(pip), 1)
            self.assertIn("-c", pip[0])
            res = SC.uninstall_component("safety_classifier", self.install)
            self.assertTrue(res["ok"])
            self.assertFalse(SF.status(self.install)["ready"])

    def test_adult_checkpoint_not_installed_if_classifier_fails(self):
        self.make_python()
        async def run():
            jobs = SC.SetupJobs()
            job = jobs.start_install(["img_adult_sd15"], str(self.install), {"id": "vram_4"}, adult_enabled=True)
            for _ in range(100):
                if job["status"] != "running":
                    break
                await asyncio.sleep(.02)
            return job
        with mock.patch.object(SC, "install_safety_classifier", side_effect=RuntimeError("broken install")), \
             mock.patch.object(SC, "download_file", new=mock.AsyncMock()) as dl:
            job = asyncio.run(run())
            dl.assert_not_called()
        self.assertEqual(job["done"], [])
        self.assertEqual({e["id"] for e in job["errors"]}, {"safety_classifier", "img_adult_sd15"})


class TestServerAutomaticInstall(Base):
    def test_enabling_adult_studio_waits_for_drive_choice(self):
        from jiv import server
        class Req:
            async def json(self):
                return {"confirm_18": True, "fictional_adults_only": True}
        fake_cfg = Cfg(self.url, self.install)
        fake_cfg.update = lambda d: fake_cfg.d.update(d)
        jobs = mock.MagicMock()
        jobs.jobs = {}
        jobs.start_install.return_value = {"id": "job1"}
        async def status():
            return {"enabled": True}
        with mock.patch.object(server, "cfg", fake_cfg), mock.patch.object(server, "db", self.db), \
             mock.patch.object(server, "setup_jobs", jobs), mock.patch.object(server, "adult_status", status), \
             mock.patch.object(SF, "comfy_python", return_value=sys.executable), \
             mock.patch.object(SC, "classify_tier", return_value={"id": "cpu_only"}):
            result = asyncio.run(server.adult_enable(Req()))
        self.assertIsNone(result["safety_install_job"])
        self.assertTrue(result["safety_needs_drive"])
        jobs.start_install.assert_not_called()   # fail-closed until the user chooses a drive

    def test_setup_endpoint_adds_classifier_to_selected_install(self):
        from jiv import server
        install = self.install
        from tests.drive_helper import token
        body = {"install_dir": str(install), "items": ["img_sd15"]}
        class Req:
            async def json(self):
                return body
        fake_cfg = Cfg(self.url, self.install)
        fake_cfg.d.update(adult_mode=True, adult_confirmed=True)
        fake_cfg.update = lambda d: fake_cfg.d.update(d)
        jobs = mock.MagicMock()
        jobs.start_install.return_value = {"id": "j"}
        with mock.patch.object(server, "cfg", fake_cfg), mock.patch.object(server, "db", self.db), \
             mock.patch.object(server, "setup_jobs", jobs), mock.patch.object(server, "SC", SC):
            plan = SC.build_plan(hw={"ram_total_gb": 16}, gpus=[], install_dir=self.install, include_adult=True)
            with mock.patch.object(SC, "build_plan", return_value=plan):
                info = asyncio.run(server.DRT.describe("/api/setup/center/install", body, str(install)))
                self.assertIn("safety_classifier", info["ids"])
                body["drive_token"] = token("/api/setup/center/install", body, str(install), ids=info["ids"])
                result = asyncio.run(server.setup_center_install(Req()))
        self.assertTrue(result["ok"], result)
        self.assertIn("safety_classifier", jobs.start_install.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
