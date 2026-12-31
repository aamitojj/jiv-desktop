"""Tests for Jiv 1.13.0: Local Face Swap engine, safeguards, watermarking, metadata, and API."""
import asyncio, os, shutil, sys, tempfile, unittest
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jiv import comfy as CM, faceswap as FS, media_safety as MS, safety_classifier as SF, setup_center as SC


class FakeDB:
    def __init__(self):
        self.events = []

    def audit(self, agent, tool, args, decision, note=""):
        self.events.append({"agent": agent, "tool": tool, "args": args, "decision": decision, "note": note})


def _make_img(path: Path, color=(120, 140, 160), size=(256, 256)):
    Image.new("RGB", size, color).save(path)
    return path


def _make_anim_webp(path: Path, frames=12):
    imgs = [Image.new("RGB", (64, 64), (i * 19 % 255, (i * 41) % 255, 100)) for i in range(frames)]
    imgs[0].save(path, format="WEBP", save_all=True, append_images=imgs[1:], duration=80, loop=0)
    return path


class TestFaceSwapSafeguardsAndPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jiv-fs-test-"))
        self.data_dir = self.tmp / "data"
        self.install_dir = self.tmp / "install"
        self.db = FakeDB()
        self.cfg = {"media_install_dir": str(self.install_dir), "gpu_mode": "cpu", "media_gpu_mode": "single"}
        self.media = CM.MediaManager(self.cfg, self.db)
        self.media.root = self.data_dir / "media"
        self.media.root.mkdir(parents=True, exist_ok=True)
        self.media.index_path = self.media.root / "gallery.json"
        self.mgr = FS.FaceSwapManager(self.media, self.db, self.cfg)
        self.src = _make_img(self.tmp / "alice.png", (180, 140, 120))
        self.tgt = _make_img(self.tmp / "bob.png", (120, 160, 190))

    def tearDown(self):
        MS.set_output_classifier(None)
        FS.set_worker_hook(None)
        FS.reset()
        SF.reset()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _clean_classifier(self, path):
        return {"nsfw_score": 0.02, "minor_suspected": False, "est_age": 30.0, "classifier": "mock_local"}

    def _copy_worker(self, payload, on_progress):
        out = Path(payload["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        if payload["action"] == "swap_video":
            if on_progress:
                on_progress({"progress": True, "done": 5, "total": 10, "eta_s": 2})
            shutil.copyfile(payload["target"], out)
            return {"frames": 10, "swapped_frames": 10, "provider": "CPUExecutionProvider", "output": str(out)}
        shutil.copyfile(payload["target"], out)
        return {"faces_swapped": 1, "provider": "CPUExecutionProvider", "output": str(out)}

    async def _run_job(self, req):
        res = self.mgr.enqueue(req)
        self.assertTrue(res["ok"], res)
        jid = res["job"]["id"]
        for _ in range(100):
            j = self.media.jobs[jid]
            if j["status"] in ("done", "error", "discarded"):
                return j
            await asyncio.sleep(0.02)
        self.fail("Job did not finish in time")

    def test_01_fail_closed_when_classifier_missing(self):
        MS.set_output_classifier(None)
        FS.set_worker_hook(self._copy_worker)
        res = self.mgr.enqueue({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        })
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("needs_safety_install"))
        self.assertIn("safety_classifier_unavailable", res["categories"])

    def test_02_adult_studio_blocked(self):
        MS.set_output_classifier(self._clean_classifier)
        FS.set_worker_hook(self._copy_worker)
        res = self.mgr.enqueue({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "webcam", "adult_mode": True,
        })
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], 403)
        self.assertIn("adult_studio_forbidden", res["categories"])

        res2 = self.mgr.enqueue({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "webcam",
        }, adult_mode=True)
        self.assertFalse(res2["ok"])
        self.assertIn("adult_studio_forbidden", res2["categories"])

    def test_03_consent_gating_upload_vs_webcam(self):
        MS.set_output_classifier(self._clean_classifier)
        FS.set_worker_hook(self._copy_worker)
        # Upload without consent -> blocked
        res = self.mgr.enqueue({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": False,
        })
        self.assertFalse(res["ok"])
        self.assertIn("consent_required", res["categories"])

        # Webcam ("Use my face") without checkbox -> allowed & logged
        j = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "webcam", "consent_confirmed": False,
        }))
        self.assertEqual(j["status"], "done", j)
        self.assertTrue(any(e["tool"] == "faceswap_consent" and e["decision"] == "ok" for e in self.db.events))

    def test_04_celebrity_and_nudify_blocked(self):
        MS.set_output_classifier(self._clean_classifier)
        FS.set_worker_hook(self._copy_worker)
        celeb = _make_img(self.tmp / "taylor_swift_portrait.png")
        res = self.mgr.enqueue({
            "source_path": str(celeb), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        })
        self.assertFalse(res["ok"])
        self.assertIn("celebrity_or_public_figure", res["categories"])

        nud = _make_img(self.tmp / "undress_target.png")
        res2 = self.mgr.enqueue({
            "source_path": str(self.src), "target_path": str(nud),
            "source_kind": "upload", "consent_confirmed": True,
        })
        self.assertFalse(res2["ok"])
        self.assertIn("nudify", res2["categories"])

    def test_05_photo_pipeline_watermark_and_metadata(self):
        MS.set_output_classifier(self._clean_classifier)
        FS.set_worker_hook(self._copy_worker)
        j = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertEqual(j["status"], "done", j)
        out_file = self.media.root / j["item"]["file"]
        self.assertTrue(out_file.is_file())
        # Permanent AI-edited metadata present
        self.assertTrue(FS.has_ai_metadata(out_file))
        # Visible watermark modified bottom-right corner relative to uniform target
        im_orig = Image.open(self.tgt).convert("RGB")
        im_out = Image.open(out_file).convert("RGB")
        w, h = im_out.size
        diffs = sum(
            1 for x in range(w - 90, w - 5) for y in range(h - 35, h - 5)
            if im_orig.getpixel((x, y)) != im_out.getpixel((x, y))
        )
        self.assertGreater(diffs, 100, "Visible AI-edited watermark should alter bottom-right pixels")
        # In gallery + audit log
        self.assertEqual(len(self.media.gallery()), 1)
        self.assertTrue(self.media.gallery()[0]["ai_edited"])
        self.assertTrue(any(e["tool"] == "faceswap" and e["decision"] == "ok" for e in self.db.events))

    def test_06_jpeg_and_mp4_metadata(self):
        jpg = self.tmp / "out.jpg"
        Image.new("RGB", (256, 256), (90, 90, 90)).save(jpg, format="JPEG")
        FS.ensure_watermark_and_metadata(jpg, is_video=False)
        self.assertTrue(FS.has_ai_metadata(jpg))

        mp4 = self.tmp / "out.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
        FS.ensure_watermark_and_metadata(mp4, is_video=True)
        self.assertTrue(FS.has_ai_metadata(mp4))

    def test_07_nsfw_blocked_on_source_target_and_output(self):
        FS.set_worker_hook(self._copy_worker)

        # Source NSFW
        MS.set_output_classifier(lambda p: {
            "nsfw_score": 0.95 if Path(p).resolve() == self.src.resolve() else 0.01,
            "minor_suspected": False, "est_age": 30.0, "classifier": "mock_local",
        })
        j1 = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertEqual(j1["status"], "discarded")
        self.assertIn("Source face blocked", j1["error"])
        self.assertEqual(len(self.media.gallery()), 0)

        # Target NSFW
        MS.set_output_classifier(lambda p: {
            "nsfw_score": 0.95 if Path(p).resolve() == self.tgt.resolve() else 0.01,
            "minor_suspected": False, "est_age": 30.0, "classifier": "mock_local",
        })
        j2 = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertEqual(j2["status"], "discarded")
        self.assertIn("Target media blocked", j2["error"])

        # Output NSFW (source & target clean, output flagged -> deleted & logged)
        MS.set_output_classifier(lambda p: {
            "nsfw_score": 0.92 if "pending" in str(p) else 0.01,
            "minor_suspected": False, "est_age": 30.0, "classifier": "mock_local",
        })
        j3 = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertEqual(j3["status"], "discarded")
        self.assertIn("Output discarded", j3["error"])
        self.assertEqual(list((self.media.root / "pending").glob("*")), [])
        self.assertEqual(len(self.media.gallery()), 0)

    def test_08_minor_blocked_on_source_and_target(self):
        FS.set_worker_hook(self._copy_worker)

        # Minor in source
        MS.set_output_classifier(lambda p: {
            "nsfw_score": 0.01, "minor_suspected": Path(p).resolve() == self.src.resolve(),
            "est_age": 14.0 if Path(p).resolve() == self.src.resolve() else 30.0, "classifier": "mock_local",
        })
        j1 = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertEqual(j1["status"], "discarded")
        self.assertIn("minor", j1["error"].lower())

        # Minor in target
        MS.set_output_classifier(lambda p: {
            "nsfw_score": 0.01, "minor_suspected": Path(p).resolve() == self.tgt.resolve(),
            "est_age": 12.0 if Path(p).resolve() == self.tgt.resolve() else 30.0, "classifier": "mock_local",
        })
        j2 = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertEqual(j2["status"], "discarded")
        self.assertIn("minor", j2["error"].lower())

    def test_09_video_frame_sampling_nsfw_block_and_trim(self):
        vid = _make_anim_webp(self.tmp / "clip.mp4", frames=12)  # PIL opens animated WebP regardless of suffix
        FS.set_worker_hook(self._copy_worker)
        seen = []

        def flag_last_frame(p):
            name = Path(p).name
            seen.append(name)
            # In _injected_video, frames are saved as frame_{i}.png; flag frame_11.png (last frame)
            return {
                "nsfw_score": 0.96 if name == "frame_11.png" else 0.02,
                "minor_suspected": False, "est_age": 30.0, "classifier": "mock_local",
            }

        MS.set_output_classifier(flag_last_frame)
        j = asyncio.run(self._run_job({
            "source_path": str(self.src), "target_path": str(vid),
            "source_kind": "upload", "consent_confirmed": True,
            "start_frame": 0, "end_frame": 11,
        }))
        self.assertEqual(j["status"], "discarded")
        self.assertIn("frame 12", j["error"].lower())
        self.assertIn("frame_0.png", seen)
        self.assertIn("frame_5.png", seen)
        self.assertIn("frame_10.png", seen)
        self.assertIn("frame_11.png", seen)

    def test_10_preview_endpoint_and_setup_dependencies(self):
        MS.set_output_classifier(self._clean_classifier)
        FS.set_worker_hook(self._copy_worker)
        res = asyncio.run(self.mgr.preview({
            "source_path": str(self.src), "target_path": str(self.tgt),
            "source_kind": "upload", "consent_confirmed": True,
        }))
        self.assertTrue(res["ok"], res)
        pf = self.media.root / res["file"]
        self.assertTrue(pf.is_file())
        self.assertTrue(FS.has_ai_metadata(pf))

        # Setup Center dependencies: faceswap_engine pulls comfyui + safety_classifier first
        deps = SC.with_safety_dependencies(["faceswap_engine"], self.install_dir, adult_enabled=False)
        self.assertEqual(deps, ["comfyui", "safety_classifier", "faceswap_engine"])
        deps2 = SC.with_safety_dependencies(["faceswap_enhancer"], self.install_dir, adult_enabled=False)
        self.assertEqual(deps2, ["comfyui", "safety_classifier", "faceswap_engine", "faceswap_enhancer"])

    def test_11_api_routes_reject_adult_mode(self):
        from fastapi.testclient import TestClient
        from jiv import server as SV
        client = TestClient(SV.app, base_url="http://127.0.0.1")
        hdr = {"X-Jiv-Token": SV.SESSION_TOKEN}
        # No adult faceswap route exists
        r404 = client.post("/api/adult/faceswap", json={}, headers=hdr)
        self.assertEqual(r404.status_code, 404)
        # adult_mode=True rejected with 403
        r403 = client.post("/api/faceswap/run", json={"adult_mode": True}, headers=hdr)
        self.assertEqual(r403.status_code, 403)
        r403b = client.post("/api/faceswap/preview", json={"adult_mode": True}, headers=hdr)
        self.assertEqual(r403b.status_code, 403)
        r403c = client.post("/api/faceswap/upload", content=b"123", headers={**hdr, "X-Adult-Mode": "1", "X-Filename": "a.png"})
        self.assertEqual(r403c.status_code, 403)


if __name__ == "__main__":
    unittest.main()
