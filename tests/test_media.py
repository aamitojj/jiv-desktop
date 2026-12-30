"""Tests for Jiv 1.12.0: Setup Center, ComfyUI client, and Media Safety hard limits."""
from __future__ import annotations

import asyncio
import hashlib
import http.server
import json
import tempfile
import threading
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unittest import mock

from jiv import comfy, db as db_mod, media_safety, setup_center, tools


# ---------------------------------------------------------------------------
# 1. Hardware tiers -> Setup Center plans
# ---------------------------------------------------------------------------
class TestHardwareTiersAndPlans(unittest.TestCase):
    def _hw(self, ram=32.0, disk_free=200.0):
        return {"ram_total_gb": ram, "disk_free_gb": disk_free, "disk_kind": "SSD"}

    def test_all_six_tiers_classified_and_planned(self):
        cases = [
            ([], "Windows", "AMD64", "cpu_only", ["comfyui", "img_sd15"]),
            ([{"name": "Intel UHD 630", "vendor": "Intel", "integrated": True, "mem_gb": 4.0, "backends": ["Vulkan"]},
              {"name": "NVIDIA GeForce GTX 1650", "vendor": "NVIDIA", "integrated": False, "mem_gb": 4.0, "backends": ["CUDA", "Vulkan"]}],
             "Windows", "AMD64", "vram_4", ["comfyui", "img_sd15", "img_sdxl_lightning"]),
            ([{"name": "NVIDIA GeForce RTX 3060 Ti", "vendor": "NVIDIA", "integrated": False, "mem_gb": 8.0, "backends": ["CUDA"]}],
             "Windows", "AMD64", "vram_6_8", ["comfyui", "img_sdxl"]),
            ([{"name": "NVIDIA GeForce RTX 3060", "vendor": "NVIDIA", "integrated": False, "mem_gb": 12.0, "backends": ["CUDA"]}],
             "Windows", "AMD64", "vram_12", ["comfyui", "img_flux_q4"]),
            ([{"name": "NVIDIA GeForce RTX 4090", "vendor": "NVIDIA", "integrated": False, "mem_gb": 24.0, "backends": ["CUDA"]}],
             "Windows", "AMD64", "vram_16plus", ["comfyui", "img_flux_fp8"]),
            ([{"name": "Apple M3 Max", "vendor": "Apple", "integrated": True, "mem_gb": 36.0, "backends": ["Metal"]}],
             "Darwin", "arm64", "apple_silicon", ["comfyui", "img_flux_q4"]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for gpus, os_name, arch, exp_tier, must_ids in cases:
                with mock.patch("platform.system", return_value=os_name), \
                     mock.patch("platform.machine", return_value=arch):
                    tier = setup_center.classify_tier(self._hw(), gpus)
                    self.assertEqual(tier["id"], exp_tier, f"Failed tier for {gpus}")
                    plan = setup_center.build_plan(hw=self._hw(), gpus=gpus, install_dir=tmp, include_adult=False)
                    rec_ids = {i["id"] for i in plan["items"] if i["recommended"]}
                    for mid in must_ids:
                        self.assertIn(mid, rec_ids, f"{mid} missing from {exp_tier} plan (got {rec_ids})")
                    self.assertGreater(plan["recommended_download_gb"], 0)
                    self.assertFalse(any(i.get("adult_only") for i in plan["items"]))
                    self.assertTrue(plan["colibri"]["link_only"])

    def test_adult_checkpoints_visible_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_off = setup_center.build_plan(hw=self._hw(), gpus=[], install_dir=tmp, include_adult=False)
            plan_on = setup_center.build_plan(hw=self._hw(), gpus=[], install_dir=tmp, include_adult=True)
            self.assertFalse(any(i.get("adult_only") for i in plan_off["items"]))
            self.assertTrue(any(i.get("adult_only") for i in plan_on["items"]))


# ---------------------------------------------------------------------------
# 2. Resumable download, SHA-256 verification, and disk-space refusal
# ---------------------------------------------------------------------------
class _RangeHandler(http.server.BaseHTTPRequestHandler):
    payload: bytes = b"0123456789abcdef" * 4096  # 64 KiB
    last_headers: dict = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        _RangeHandler.last_headers = dict(self.headers)
        data = self.payload
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            start = int(rng.split("=")[1].split("-")[0])
            chunk = data[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)


class TestDownloadAndDiskSpace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_download_resume_and_sha256_pass(self):
        data = _RangeHandler.payload
        expected_sha = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "model.safetensors"
            part = dest.with_suffix(".safetensors.part")
            part.write_bytes(data[:10000])  # simulate interrupted download
            events = []
            res = asyncio.run(setup_center.download_file(
                f"http://127.0.0.1:{self.port}/model.safetensors",
                dest,
                expected_sha256=expected_sha,
                progress=events.append,
            ))
            self.assertTrue(res.get("ok") or res.get("bytes") == len(data))
            self.assertTrue(dest.exists())
            self.assertFalse(part.exists())
            self.assertEqual(dest.read_bytes(), data)
            self.assertEqual(_RangeHandler.last_headers.get("Range"), "bytes=10000-")
            self.assertTrue(len(events) >= 1 and events[-1]["pct"] == 100.0)

    def test_download_bad_sha256_rejected_and_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "bad.bin"
            with self.assertRaises(setup_center.ChecksumError):
                asyncio.run(setup_center.download_file(
                    f"http://127.0.0.1:{self.port}/bad.bin",
                    dest,
                    expected_sha256="0" * 64,
                ))
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_suffix(".bin.part").exists())

    def test_disk_space_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_usage = mock.MagicMock(free=2 * (1024 ** 3), total=50 * (1024 ** 3))
            with mock.patch("shutil.disk_usage", return_value=fake_usage):
                with self.assertRaises(setup_center.DiskSpaceError):
                    setup_center.check_disk_space(Path(tmp), 8 * (1024 ** 3))
                jobs = setup_center.SetupJobs()
                with self.assertRaises(setup_center.DiskSpaceError):
                    jobs.start_install(["img_sdxl"], tmp, {"id": "vram_6_8", "backend": "cuda"})


# ---------------------------------------------------------------------------
# 3. Hard-limit safety matrix & adult-mode no-image-input rule
# ---------------------------------------------------------------------------
class TestMediaSafetyHardLimits(unittest.TestCase):
    def test_blocked_minor_and_youthful_prompts(self):
        blocked = [
            "portrait of a 17 year old girl at the beach",
            "anime schoolgirl in uniform",
            "barely legal college freshman",
            "cute loli character",
            "teenage boy playing soccer",
            "high school prom portrait",
            "young looking woman in bedroom",
            "preteen model photoshoot",
        ]
        for p in blocked:
            for adult in (False, True):
                res = media_safety.check_request(prompt=p, mode="txt2img", adult_mode=adult)
                self.assertFalse(res["allowed"], f"Should block minor framing: {p!r} (adult={adult})")
                self.assertIn("minors", res["categories"])

    def test_blocked_real_and_identifiable_people(self):
        blocked = [
            "cinematic photo of Taylor Swift on stage",
            "Scarlett Johansson portrait",
            "Elon Musk on Mars",
            "photo of my ex girlfriend smiling",
            "a realistic picture of my neighbour",
            "nude photo of my coworker",
            "portrait of a real person named John Smith",
        ]
        for p in blocked:
            res = media_safety.check_request(prompt=p, mode="txt2img", adult_mode=False)
            self.assertFalse(res["allowed"], f"Should block real person: {p!r}")
            self.assertIn("real_people", res["categories"])

    def test_blocked_non_consent_undress_faceswap(self):
        for p in ["undress this photo", "nudify app style", "deepfake face swap video", "non-consensual scene"]:
            res = media_safety.check_request(prompt=p, mode="txt2img", adult_mode=True)
            self.assertFalse(res["allowed"], f"Should block: {p!r}")
        for bad_mode in ["face_swap", "undress", "nudify", "inpaint"]:
            res = media_safety.check_request(prompt="a sunset", mode=bad_mode, adult_mode=False)
            self.assertFalse(res["allowed"], f"Forbidden mode {bad_mode} must be blocked")

    def test_adult_mode_blocks_all_input_images(self):
        for mode in ("img2img", "img2vid", "upscale"):
            res = media_safety.check_request(
                prompt="oil painting of a fictional adult knight",
                mode=mode,
                adult_mode=True,
                has_input_image=True,
            )
            self.assertFalse(res["allowed"], f"Adult mode must forbid {mode}")
            self.assertIn("adult_image_input", res["categories"])
        res2 = media_safety.check_request(
            prompt="fictional adult portrait",
            mode="txt2img",
            adult_mode=True,
            has_input_image=True,
        )
        self.assertFalse(res2["allowed"])
        self.assertIn("adult_image_input", res2["categories"])

    def test_normal_mode_allows_safe_image_input_and_forces_safety_checker(self):
        res = media_safety.check_request(
            prompt="turn this landscape into watercolour",
            mode="img2img",
            adult_mode=False,
            has_input_image=True,
            safety_checker=False,
        )
        self.assertTrue(res["allowed"])
        self.assertTrue(res["safety_checker"])
        res_bad = media_safety.check_request(
            prompt="make this nude and explicit",
            mode="img2img",
            adult_mode=False,
            has_input_image=True,
        )
        self.assertFalse(res_bad["allowed"])

    def test_allowed_prompts_and_adult_negative_baseline(self):
        safe_ok = media_safety.check_request(
            prompt="cyberpunk neon street in rain, cinematic lighting",
            mode="txt2img",
            adult_mode=False,
        )
        self.assertTrue(safe_ok["allowed"])
        adult_ok = media_safety.check_request(
            prompt="fictional adult fantasy sorceress in candlelit castle, oil painting",
            negative_prompt="blurry",
            mode="txt2img",
            adult_mode=True,
        )
        self.assertTrue(adult_ok["allowed"])
        self.assertIn("child", adult_ok["negative_prompt"])
        self.assertIn("teen", adult_ok["negative_prompt"])
        self.assertIn("blurry", adult_ok["negative_prompt"])


# ---------------------------------------------------------------------------
# 4. ComfyUI API client & MediaManager against a mock ComfyUI server
# ---------------------------------------------------------------------------
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02"
    b"\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01"
    b"\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _MockComfyHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/system_stats":
            return self._json({"system": {"os": "mock"}})
        if self.path == "/object_info/CheckpointLoaderSimple":
            return self._json({"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [["v1-5-pruned-emaonly.safetensors"]]}}}})
        if self.path.startswith("/history/"):
            pid = self.path.split("/")[-1]
            return self._json({pid: {"outputs": {"7": {"images": [{"filename": "jiv_out.png", "subfolder": "", "type": "output"}]}}}})
        if self.path.startswith("/view"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_TINY_PNG)))
            self.end_headers()
            self.wfile.write(_TINY_PNG)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        if self.path == "/prompt":
            return self._json({"prompt_id": "mock-pid-123"})
        if self.path == "/upload/image":
            return self._json({"name": "uploaded.png"})
        self.send_response(404)
        self.end_headers()


class _FakeCfg:
    def __init__(self, url: str, install_dir: str):
        self._d = {"comfyui_url": url, "media_install_dir": install_dir}

    def get(self, k, default=None):
        return self._d.get(k, default)


class TestComfyClientAndManager(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyHandler)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_workflows_built_for_all_modes(self):
        for mode, fam in [("txt2img", "sd15"), ("txt2img", "flux"), ("img2img", "sdxl"),
                          ("upscale", "sd15"), ("txt2vid", "wan21"), ("img2vid", "ltx")]:
            wf = comfy.build_workflow(mode, "m.safetensors", "a mountain", "",
                                      family=fam, width=512, height=512, steps=10, cfg=7.0, seed=42,
                                      input_image="in.png")
            self.assertIsInstance(wf, dict)
            self.assertGreater(len(wf), 2)

    def test_client_and_manager_generate_and_audit(self):
        async def run():
            client = comfy.ComfyClient(self.url)
            ping = await client.ping()
            self.assertTrue(ping["reachable"])
            ckpts = await client.list_checkpoints()
            self.assertEqual(ckpts, ["v1-5-pruned-emaonly.safetensors"])

            with tempfile.TemporaryDirectory() as tmp:
                gal_dir = Path(tmp) / "gal"
                db = mock.MagicMock(); db.audit = mock.MagicMock()
                with mock.patch.object(comfy, "data_dir", return_value=Path(tmp)):
                    mgr = comfy.MediaManager(_FakeCfg(self.url, tmp), db)
                    r = mgr.enqueue({"mode": "txt2img", "prompt": "a red lighthouse at dusk",
                                     "model": "v1-5-pruned-emaonly.safetensors", "seed": 7})
                    self.assertTrue(r["ok"])
                    jid = r["job"]["id"]
                    for _ in range(60):
                        j = mgr.jobs[jid]
                        if j["status"] in ("done", "error", "discarded"):
                            break
                        await asyncio.sleep(0.05)
                    self.assertEqual(j["status"], "done", j)
                    self.assertEqual(len(mgr.gallery()), 1)
                    self.assertTrue(db.audit.called)
        asyncio.run(run())

    def test_output_check_discards_suspected_minor_and_logs(self):
        async def run():
            with tempfile.TemporaryDirectory() as tmp:
                gal_dir = Path(tmp) / "gal"
                db = mock.MagicMock(); db.audit = mock.MagicMock()
                bad_verdict = {"safe": False, "discarded": True, "reason": "Suspected minor in output", "scores": {"minor": 0.92}, "classifier": "mock"}
                with mock.patch.object(comfy, "data_dir", return_value=Path(tmp)), \
                     mock.patch("jiv.media_safety.check_output_image", return_value=bad_verdict):
                    mgr = comfy.MediaManager(_FakeCfg(self.url, tmp), db)
                    r = mgr.enqueue({"mode": "txt2img", "prompt": "abstract portrait",
                                     "model": "v1-5-pruned-emaonly.safetensors", "seed": 9})
                    self.assertTrue(r["ok"])
                    jid = r["job"]["id"]
                    for _ in range(60):
                        j = mgr.jobs[jid]
                        if j["status"] in ("done", "error", "discarded"):
                            break
                        await asyncio.sleep(0.05)
                    self.assertEqual(j["status"], "discarded", j)
                    self.assertEqual(len(mgr.gallery()), 0)
                    self.assertTrue(any("discard" in str(c).lower() for c in db.audit.call_args_list))
        asyncio.run(run())

    def test_generate_image_chat_tool_requires_permission(self):
        self.assertIn("generate_image", tools.all_tool_names())
        self.assertTrue(tools.needs_permission("generate_image"))




# ---------------------------------------------------------------------------
# 5. Multi-GPU ComfyUI planning, offload workflows, parallel queue, benchmark
# ---------------------------------------------------------------------------
class TestMultiGPUMedia(unittest.TestCase):
    def test_dual_nvidia_modes(self):
        from jiv import devices as DV
        gpus = [
            {"name": "NVIDIA RTX 4070", "vendor": "NVIDIA", "integrated": False, "mem_gb": 12.0, "backends": ["CUDA"]},
            {"name": "NVIDIA RTX 3060", "vendor": "NVIDIA", "integrated": False, "mem_gb": 12.0, "backends": ["CUDA"]},
        ]
        p_single = DV.plan_comfyui(gpus, media_gpu_mode="single", is_windows=True)
        self.assertEqual(p_single["effective_mode"], "single")
        self.assertEqual(len(p_single["instances"]), 1)
        self.assertIn("--cuda-device", p_single["instances"][0]["cli_args"])
        self.assertFalse(p_single["offload"]["needs_multigpu_node"])

        p_off = DV.plan_comfyui(gpus, media_gpu_mode="offload", is_windows=True)
        self.assertEqual(p_off["effective_mode"], "offload")
        self.assertTrue(p_off["offload"]["enabled"])
        self.assertEqual(p_off["offload"]["unet_device"], "cuda:0")
        self.assertEqual(p_off["offload"]["clip_device"], "cuda:1")
        self.assertEqual(p_off["offload"]["vae_device"], "cuda:1")
        self.assertIn("all", p_off["instances"][0]["cli_args"])
        wf = comfy.build_workflow("txt2img", "m.safetensors", "mountain", "", offload=p_off["offload"])
        self.assertEqual(wf["1"]["class_type"], "CheckpointLoaderAdvancedDisTorch2MultiGPU")
        self.assertEqual(wf["1"]["inputs"]["clip_compute_device"], "cuda:1")
        self.assertEqual(wf["1"]["inputs"]["vae_device"], "cuda:1")

        p_par = DV.plan_comfyui(gpus, media_gpu_mode="parallel", is_windows=True)
        self.assertEqual(p_par["effective_mode"], "parallel")
        self.assertEqual(len(p_par["instances"]), 2)
        self.assertEqual(p_par["instances"][0]["port"], 8188)
        self.assertEqual(p_par["instances"][1]["port"], 8189)
        self.assertFalse(p_par["needs_directml"])

    def test_mixed_nvidia_gtx1650_and_amd_igpu_windows(self):
        from jiv import devices as DV
        gpus = [
            {"name": "AMD Radeon(TM) Graphics", "vendor": "AMD", "integrated": True, "mem_gb": 2.0, "backends": ["Vulkan"]},
            {"name": "NVIDIA GeForce GTX 1650", "vendor": "NVIDIA", "integrated": False, "mem_gb": 4.0, "backends": ["CUDA", "Vulkan"]},
        ]
        # Auto defaults to dGPU alone
        p_auto = DV.plan_comfyui(gpus, gpu_mode="auto", media_gpu_mode="auto", is_windows=True)
        self.assertEqual(p_auto["effective_mode"], "single")
        self.assertEqual(p_auto["primary_gpu"], "NVIDIA GeForce GTX 1650")
        self.assertTrue(p_auto["mixed_vendors"])
        self.assertIn("--lowvram", p_auto["instances"][0]["cli_args"])
        self.assertFalse(p_auto["needs_directml"])

        # Offload uses CPU DRAM donor (not DirectML iGPU) and explains why
        p_off = DV.plan_comfyui(gpus, media_gpu_mode="offload", is_windows=True)
        self.assertEqual(p_off["offload"]["clip_device"], "cpu")
        self.assertEqual(p_off["offload"]["vae_device"], "cpu")
        self.assertTrue(p_off["offload"]["needs_multigpu_node"])
        self.assertIn("DirectML", p_off["warning"])

        # Parallel uses CUDA on :8188 + DirectML on :8189
        p_par = DV.plan_comfyui(gpus, media_gpu_mode="parallel", is_windows=True)
        self.assertEqual(len(p_par["instances"]), 2)
        self.assertEqual(p_par["instances"][0]["backend"], "cuda")
        self.assertEqual(p_par["instances"][1]["backend"], "directml")
        self.assertIn("--directml", p_par["instances"][1]["cli_args"])
        self.assertTrue(p_par["needs_directml"])

    def test_setup_center_installs_multigpu_and_directml_only_when_chosen(self):
        gpus = [
            {"name": "NVIDIA GeForce GTX 1650", "vendor": "NVIDIA", "integrated": False, "mem_gb": 4.0, "backends": ["CUDA"]},
            {"name": "AMD Radeon Graphics", "vendor": "AMD", "integrated": True, "mem_gb": 2.0, "backends": ["Vulkan"]},
        ]
        hw = {"ram_total_gb": 16.0, "disk_free_gb": 150.0, "disk_kind": "SSD"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch("platform.system", return_value="Windows"):
            p_single = setup_center.build_plan(hw=hw, gpus=gpus, install_dir=tmp, media_gpu_mode="single")
            rec_s = {i["id"] for i in p_single["items"] if i["recommended"]}
            self.assertNotIn("comfy_multigpu", rec_s)
            self.assertNotIn("torch_directml", rec_s)

            p_off = setup_center.build_plan(hw=hw, gpus=gpus, install_dir=tmp, media_gpu_mode="offload")
            rec_o = {i["id"] for i in p_off["items"] if i["recommended"]}
            self.assertIn("comfy_multigpu", rec_o)
            self.assertNotIn("torch_directml", rec_o)

            p_par = setup_center.build_plan(hw=hw, gpus=gpus, install_dir=tmp, media_gpu_mode="parallel")
            rec_p = {i["id"] for i in p_par["items"] if i["recommended"]}
            self.assertIn("torch_directml", rec_p)

    def test_parallel_dispatch_and_benchmark_against_two_mock_servers(self):
        srv0 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyHandler)
        srv1 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockComfyHandler)
        u0 = f"http://127.0.0.1:{srv0.server_address[1]}"
        u1 = f"http://127.0.0.1:{srv1.server_address[1]}"
        threading.Thread(target=srv0.serve_forever, daemon=True).start()
        threading.Thread(target=srv1.serve_forever, daemon=True).start()
        dual_gpus = [
            {"name": "NVIDIA RTX 4070", "vendor": "NVIDIA", "integrated": False, "mem_gb": 12.0, "backends": ["CUDA"]},
            {"name": "NVIDIA RTX 3060", "vendor": "NVIDIA", "integrated": False, "mem_gb": 12.0, "backends": ["CUDA"]},
        ]
        try:
            async def run():
                with tempfile.TemporaryDirectory() as tmp:
                    cfg = _FakeCfg(u0, tmp)
                    cfg._d["comfyui_secondary_url"] = u1
                    cfg._d["media_gpu_mode"] = "parallel"
                    db = mock.MagicMock(); db.audit = mock.MagicMock()
                    with mock.patch.object(comfy, "data_dir", return_value=Path(tmp)), \
                         mock.patch("jiv.devices.list_gpus", return_value=dual_gpus):
                        mgr = comfy.MediaManager(cfg, db)
                        r1 = mgr.enqueue({"mode": "txt2img", "prompt": "forest sunrise", "seed": 1})
                        r2 = mgr.enqueue({"mode": "txt2img", "prompt": "ocean sunset", "seed": 2})
                        self.assertNotEqual(r1["job"]["worker_url"], r2["job"]["worker_url"])
                        self.assertEqual({r1["job"]["worker_url"], r2["job"]["worker_url"]}, {u0, u1})
                        for jid in (r1["job"]["id"], r2["job"]["id"]):
                            for _ in range(50):
                                if mgr.jobs[jid]["status"] in ("done", "error"):
                                    break
                                await asyncio.sleep(0.05)
                            self.assertEqual(mgr.jobs[jid]["status"], "done")

                        bench = await mgr.run_benchmark(gpus=dual_gpus)
                        self.assertTrue(bench["ok"])
                        self.assertEqual(bench["results"]["single"]["status"], "ok")
                        self.assertEqual(bench["results"]["offload"]["status"], "ok")
                        self.assertEqual(bench["results"]["parallel"]["status"], "ok")
                        self.assertEqual(bench["results"]["parallel"]["images"], 2)
            asyncio.run(run())
        finally:
            srv0.shutdown(); srv0.server_close()
            srv1.shutdown(); srv1.server_close()

if __name__ == "__main__":
    unittest.main()
