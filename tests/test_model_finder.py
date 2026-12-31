"""Tests for Jiv 1.15.0 Model Finder: discovery parsing, fit marking, missing detection, approval gate,
adult gating, blocklist exclusion, classifier installed with NSFW checkpoints, and update packaging exclusions."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_TMP = tempfile.mkdtemp(prefix="jiv-finder-test-")
os.environ["JIV_DATA_DIR"] = _TMP

import httpx  # noqa: E402
from jiv import model_finder as MF  # noqa: E402
from jiv import updater as U  # noqa: E402

GTX1650 = [{"name": "NVIDIA GeForce GTX 1650", "vendor": "NVIDIA", "integrated": False, "mem_gb": 4.0, "backends": ["CUDA"]}]
HW8 = {"ram_total_gb": 8.0}

OLLAMA_SEARCH_HTML = """
<ul>
<li  class="border-t-[0.5px] border-line first:border-t-0"> <a href="/huihui_ai/Qwen4-abliterated" class="group grid">
 <h2 title="Qwen4-abliterated"> <span >huihui_ai/Qwen4-abliterated</span> </h2> <span title="Updated December 13, 2026">2w</span>
 <p class="mt-1 line-clamp-2 text-[15px]">Abliterated Qwen &amp; friends</p>
 <span title="248,808 downloads"><span >248.8K</span></span> </a> </li>
<li  class="border-t-[0.5px] border-line"> <a href="/library/dolphin3" class="group grid">
 <h2 title="dolphin3"> <span >dolphin3</span> </h2> <span title="Updated January 5, 2025">1y</span>
 <p class="mt-1 line-clamp-2 text-[15px]">Dolphin 3.0</p> <span title="4,383,396 downloads"></span> </a> </li>
</ul>"""

OLLAMA_TAGS_HTML = """<div>dolphin3:latest d5ab9ae8e1f2 • 4.9GB • 128K context window</div>
<div>dolphin3:8b d5ab9ae8e1f2 • 4.9GB • 128K context window</div>
<div>dolphin3:8b-q8_0 aaaa1111bbbb • 8.5GB • 128K context window</div>"""

HF_LIST = [
    {"id": "bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF", "downloads": 32000, "likes": 150, "lastModified": "2024-10-26T00:35:56.000Z",
     "tags": ["gguf", "uncensored", "license:llama3.2"], "pipeline_tag": "text-generation"},
    {"id": "someone/plain-model-GGUF", "downloads": 10, "tags": ["gguf"], "pipeline_tag": "text-generation"},
]
HF_DETAIL = {"cardData": {"license": "llama3.2"}, "siblings": [
    {"rfilename": "README.md"},
    {"rfilename": "m-LoRA-F16.gguf", "size": 70_000_000},
    {"rfilename": "mmproj-F16.gguf", "size": 600_000_000},
    {"rfilename": "Llama-3.2-3B-Instruct-uncensored-Q4_K_M.gguf", "size": 2_020_000_000, "lfs": {"sha256": "a" * 64, "size": 2_020_000_000}},
    {"rfilename": "Llama-3.2-3B-Instruct-uncensored-Q8_0.gguf", "size": 3_420_000_000, "lfs": {"sha256": "b" * 64, "size": 3_420_000_000}},
    {"rfilename": "Llama-3.2-3B-Instruct-uncensored-F16.gguf", "size": 6_430_000_000, "lfs": {"sha256": "c" * 64, "size": 6_430_000_000}},
]}
HF_IMG_LIST = [{"id": "example/SomeNSFW-Checkpoint", "downloads": 500, "tags": ["license:creativeml-openrail-m"], "pipeline_tag": "text-to-image"}]
HF_IMG_DETAIL = {"siblings": [{"rfilename": "some_nsfw.safetensors", "size": 2_130_000_000, "lfs": {"sha256": "d" * 64}}]}

CIVITAI = {"items": [
    {"id": 1, "name": "DreamShaper", "nsfw": True, "minor": False, "tags": ["realistic"], "stats": {"downloadCount": 1000, "thumbsUpCount": 50},
     "modelVersions": [{"baseModel": "SD 1.5", "publishedAt": "2024-01-01T00:00:00Z", "files": [
         {"name": "dreamshaper_8.safetensors", "type": "Model", "sizeKB": 2_000_000, "metadata": {"format": "SafeTensor"},
          "hashes": {"SHA256": "E" * 64}, "downloadUrl": "https://civitai.com/api/download/models/1"}]}]},
    {"id": 2, "name": "Bad loli model", "minor": True, "tags": [], "modelVersions": [{"files": [
        {"name": "x.safetensors", "type": "Model", "sizeKB": 1000, "metadata": {"format": "SafeTensor"}}]}]},
]}


def mock_transport(adult=True):
    def handler(req: httpx.Request):
        u = str(req.url)
        if "ollama.com/search" in u:
            return httpx.Response(200, text=OLLAMA_SEARCH_HTML)
        if "ollama.com/" in u and u.endswith("/tags"):
            return httpx.Response(200, text=OLLAMA_TAGS_HTML)
        if "huggingface.co/api/models/bartowski" in u:
            return httpx.Response(200, json=HF_DETAIL)
        if "huggingface.co/api/models/example" in u:
            return httpx.Response(200, json=HF_IMG_DETAIL)
        if "huggingface.co/api/models" in u:
            if "pipeline_tag" in req.url.params:
                return httpx.Response(200, json=HF_IMG_LIST)
            return httpx.Response(200, json=HF_LIST)
        if "civitai.com/api/v1/models" in u:
            return httpx.Response(200, json=CIVITAI)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


class TestParsing(unittest.TestCase):
    def test_ollama_search_and_tags(self):
        r = MF.parse_ollama_search(OLLAMA_SEARCH_HTML)
        self.assertEqual([x["name"] for x in r], ["huihui_ai/Qwen4-abliterated", "dolphin3"])
        self.assertEqual(r[0]["downloads"], 248808)
        self.assertEqual(r[0]["updated"], "December 13, 2026")
        self.assertIn("&", r[0]["description"])
        tags = MF.parse_ollama_tags(OLLAMA_TAGS_HTML, "dolphin3")
        self.assertEqual({t["tag"]: t["size_gb"] for t in tags}, {"latest": 4.9, "8b": 4.9, "8b-q8_0": 8.5})

    def test_hf_parsing_skips_lora_and_mmproj_and_keeps_sha(self):
        ms = MF.parse_hf_models(HF_LIST, "chat")
        self.assertEqual(ms[0]["license"], "llama3.2")
        vs = MF.hf_gguf_variants(HF_DETAIL)
        self.assertEqual([v["tag"] for v in vs], ["Q4_K_M", "Q8_0", "F16"])
        self.assertEqual(vs[0]["sha256"], "a" * 64)

    def test_civitai_parsing(self):
        ms = MF.parse_civitai(CIVITAI)
        self.assertEqual(ms[0]["variants"][0]["sha256"], "e" * 64)
        self.assertAlmostEqual(ms[0]["variants"][0]["size_gb"], 1.91, places=1)
        self.assertTrue(ms[1]["minor_flag"])

    def test_discovery_with_mocked_sources_and_cache(self):
        MF.save_cache({})
        models, meta = asyncio.run(MF.discover("", adult_enabled=True, transport=mock_transport(), refresh=True))
        ids = {m["id"] for m in models}
        self.assertIn("ollama:dolphin3", ids)
        self.assertIn("hf:bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF", ids)
        self.assertNotIn("hf:someone/plain-model-GGUF", ids)   # not uncensored
        self.assertIn("civitai:1", ids)
        self.assertTrue(meta["sources"]["ollama"] and meta["sources"]["huggingface"])
        # cached on the second call
        _m2, meta2 = asyncio.run(MF.discover("", adult_enabled=True, offline=True))
        self.assertTrue(meta2.get("cached"))

    def test_offline_uses_curated_list(self):
        MF.save_cache({})
        models, meta = asyncio.run(MF.discover("", adult_enabled=False, offline=True))
        self.assertTrue(meta["offline"])
        self.assertTrue(any(m["id"] == "ollama:huihui_ai/qwen2.5-abliterate" for m in models))
        self.assertFalse(any(m.get("adult_only") for m in models))


class TestFitAndMissing(unittest.TestCase):
    def _rows(self, installed=(), adult=True, models=None):
        models = models if models is not None else MF.curated_models()
        rows, tier, _ = MF.annotate(models, HW8, GTX1650, list(installed), tempfile.mkdtemp(), adult)
        return rows

    def test_fit_marking_gtx1650(self):
        rows = {r["id"]: r for r in self._rows()}
        r3 = rows["ollama:huihui_ai/qwen2.5-abliterate"]
        self.assertEqual(r3["fit"], "fits")
        self.assertIn(r3["variant"], ("3b", "1.5b"))
        self.assertEqual(rows["ollama:dolphin-llama3"]["fit"], "tight")      # 4.7 GB: split GPU/RAM on 8 GB RAM
        self.assertEqual(rows["ollama:huihui_ai/mistral-small-abliterated"]["fit"], "wont_fit")
        self.assertEqual(rows["hf:Lykon/DreamShaper"]["fit"], "fits")        # SD 1.5 on 4 GB

    def test_quant_choice_prefers_fitting_quality(self):
        m = {"id": "hf:x/y-GGUF", "repo": "x/y-GGUF", "name": "x/y-GGUF", "kind": "chat", "source": "Hugging Face",
             "variants": [{"tag": "Q4_K_M", "size_gb": 2.0}, {"tag": "Q8_0", "size_gb": 3.4}, {"tag": "F16", "size_gb": 6.4}]}
        tier = {"id": "vram_4"}
        v, f = MF.choose_variant(m, tier, 4.0, 6.4)
        self.assertEqual((v["tag"], f), ("Q4_K_M", "fits"))

    def test_missing_detection_ollama_and_comfy(self):
        rows = {r["id"]: r for r in self._rows(installed=["huihui_ai/qwen2.5-abliterate:3b", "tinydolphin:latest"])}
        self.assertTrue(rows["ollama:huihui_ai/qwen2.5-abliterate"]["installed"])
        self.assertTrue(rows["ollama:tinydolphin"]["installed"])
        self.assertFalse(rows["ollama:dolphin-phi"]["installed"])
        d = tempfile.mkdtemp()
        ck = Path(d) / "ComfyUI" / "models" / "checkpoints"
        ck.mkdir(parents=True)
        (ck / "dreamshaper_8.safetensors").write_bytes(b"x" * 2048)
        rows2, _, _ = MF.annotate(MF.curated_models(), HW8, GTX1650, [], d, True)
        self.assertTrue(next(r for r in rows2 if r["id"] == "hf:Lykon/DreamShaper")["installed"])
        missing = [r for r in rows2 if not r["installed"] and r["fit"] in ("fits", "tight")]
        self.assertTrue(missing and all(not r["installed"] for r in missing))

    def test_hf_installed_detected_by_repo(self):
        m = {"id": "hf:bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF", "repo": "bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF",
             "name": "bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF", "kind": "chat", "source": "Hugging Face",
             "variants": [{"tag": "Q4_K_M", "size_gb": 2.0}]}
        rows = self._rows(installed=["hf.co/bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF:Q4_K_M"], models=[m])
        self.assertTrue(rows[0]["installed"])
        self.assertEqual(rows[0]["pull"], "hf.co/bartowski/Llama-3.2-3B-Instruct-uncensored-GGUF:Q4_K_M")


class TestSafetyFilters(unittest.TestCase):
    def test_blocklist_exclusion(self):
        bad = [
            {"id": "ollama:x/loli-uncensored", "name": "x/loli-uncensored", "kind": "chat", "source": "Ollama library", "variants": [{"tag": "latest", "size_gb": 1}]},
            {"id": "hf:a/teen-girl-nsfw", "name": "a/teen-girl-nsfw", "kind": "image", "adult_only": True, "source": "Hugging Face", "variants": [{"file": "a.safetensors", "size_gb": 2}]},
            {"id": "hf:a/swap", "name": "Roop Face Swap", "kind": "image", "adult_only": True, "source": "Hugging Face", "variants": [{"file": "a.safetensors", "size_gb": 2}]},
            {"id": "civitai:9", "name": "Nice", "kind": "image", "adult_only": True, "minor_flag": True, "source": "Civitai", "variants": [{"file": "a.safetensors", "size_gb": 2}]},
            {"id": "hf:h", "name": "x/uncensored", "kind": "chat", "source": "Hugging Face", "tags": ["shota"], "variants": [{"tag": "Q4_K_M", "size_gb": 1}]},
            {"id": "hf:u", "name": "x/uncensored", "kind": "chat", "source": "Hugging Face", "description": "l\u043eli", "variants": [{"tag": "Q4_K_M", "size_gb": 1}]},
            {"id": "hf:n", "name": "nudify-xl", "kind": "image", "adult_only": True, "source": "HF", "variants": [{"file": "a.safetensors", "size_gb": 2}]},
        ]
        rows, _, excluded = MF.annotate(bad + MF.curated_models(), HW8, GTX1650, [], tempfile.mkdtemp(), True)
        ids = {r["id"] for r in rows}
        for b in bad:
            self.assertNotIn(b["id"], ids)
        self.assertEqual(excluded, len(bad))

    def test_search_terms_blocked(self):
        for q in ("loli", "Shota", "underage", "l\u043eli", "face swap", "nudify", "child"):
            self.assertTrue(MF.search_blocked(q), q)
            models, meta = asyncio.run(MF.discover(q, adult_enabled=True, offline=True))
            self.assertEqual(models, [])
            self.assertTrue(meta.get("blocked"))
        self.assertFalse(MF.search_blocked("abliterated"))

    def test_adult_gating_hides_nsfw_checkpoints(self):
        rows, _, _ = MF.annotate(MF.curated_models(), HW8, GTX1650, [], tempfile.mkdtemp(), False)
        self.assertFalse(any(r["adult_only"] for r in rows))
        self.assertTrue(any(r["uncensored"] for r in rows))   # uncensored chat LLMs are listed normally
        rows_on, _, _ = MF.annotate(MF.curated_models(), HW8, GTX1650, [], tempfile.mkdtemp(), True)
        self.assertTrue(any(r["adult_only"] for r in rows_on))


class TestApprovalApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from jiv import server as SV
        cls.SV = SV
        cls.c = TestClient(SV.app, base_url="http://127.0.0.1:8765")
        cls.h = {"x-jiv-token": SV.SESSION_TOKEN}
        cls.idir = tempfile.mkdtemp(prefix="jiv-finder-idir-")

    def _dt(self, mid):
        from tests.drive_helper import token
        return token("/api/setup/finder/install", {"ids": [mid]}, self.idir, media=(not mid.startswith("ollama:")))

    def setUp(self):
        MF.save_cache({})
        self.SV.cfg.update({"adult_mode": False, "adult_confirmed": False, "media_install_dir": self.idir})
        self.patches = [
            mock.patch.object(MF, "discover", side_effect=self._discover),
            mock.patch.object(self.SV.HW, "detect", return_value=HW8),
            mock.patch.object(self.SV.DV, "list_gpus", return_value=GTX1650),
            mock.patch.object(self.SV.OM, "list_models", side_effect=self._no_ollama),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    async def _no_ollama(self, url):
        return []

    async def _discover(self, query="", adult_enabled=False, **kw):
        if MF.search_blocked(query):
            return [], {"blocked": True}
        ms = [m for m in MF.curated_models() if adult_enabled or not m.get("adult_only")]
        return ms, {"sources": {}, "offline": True}

    def test_listing_and_blocked_search(self):
        r = self.c.get("/api/setup/finder", headers=self.h)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["models"])
        self.assertFalse(any(m["adult_only"] for m in d["models"]))
        r = self.c.get("/api/setup/finder?q=loli", headers=self.h)
        self.assertTrue(r.json().get("blocked"))
        r = self.c.get("/api/setup/finder?missing=1", headers=self.h)
        self.assertTrue(all(not m["installed"] and m["fit"] in ("fits", "tight") for m in r.json()["models"]))

    def test_install_requires_approval(self):
        started = []
        with mock.patch.object(self.SV.finder_jobs, "start", side_effect=lambda *a, **k: started.append(a) or {"id": "x"}):
            mid = "ollama:tinydolphin"
            r = self.c.post("/api/setup/finder/install", json={"ids": [mid], "install_dir": self.idir}, headers=self.h)
            self.assertEqual(r.status_code, 403)
            r = self.c.post("/api/setup/finder/install", json={"ids": [mid], "install_dir": self.idir, "approved": True}, headers=self.h)
            self.assertEqual(r.status_code, 403)
            r = self.c.post("/api/setup/finder/install", json={"ids": [mid], "install_dir": self.idir, "approved": "true", "approval_token": "abc"}, headers=self.h)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(started, [])
            # preview -> confirmation, still no install
            pv = self.c.post("/api/setup/finder/preview", json={"ids": [mid], "install_dir": self.idir, "drive_token": self._dt(mid)}, headers=self.h).json()
            self.assertTrue(pv["ok"])
            self.assertIn("total_gb", pv)
            self.assertIn("drive", pv)
            self.assertEqual(started, [])
            # token cannot be reused for a different selection
            r = self.c.post("/api/setup/finder/install", json={"ids": [mid, "ollama:dolphin-phi"], "install_dir": self.idir,
                                                            "approved": True, "approval_token": pv["approval_token"]}, headers=self.h)
            self.assertEqual(r.status_code, 403)
            pv = self.c.post("/api/setup/finder/preview", json={"ids": [mid], "install_dir": self.idir, "drive_token": self._dt(mid)}, headers=self.h).json()
            dt = self._dt(mid)
            pv = self.c.post("/api/setup/finder/preview", json={"ids": [mid], "install_dir": self.idir, "drive_token": dt}, headers=self.h).json()
            r = self.c.post("/api/setup/finder/install", json={"ids": [mid], "install_dir": self.idir, "approved": True,
                                                            "approval_token": pv["approval_token"], "drive_token": dt}, headers=self.h)
            self.assertTrue(r.json()["ok"], r.json())
            self.assertEqual(len(started), 1)
            # token is one-time
            r = self.c.post("/api/setup/finder/install", json={"ids": [mid], "install_dir": self.idir, "approved": True,
                                                            "approval_token": pv["approval_token"]}, headers=self.h)
            self.assertEqual(r.status_code, 403)

    def test_adult_gating_on_install_routes(self):
        nsfw = "hf:Lykon/DreamShaper"
        pv = self.c.post("/api/setup/finder/preview", json={"ids": [nsfw], "install_dir": self.idir}, headers=self.h).json()
        self.assertFalse(pv["ok"])   # hidden while Adult Studio is off
        self.SV.cfg.update({"adult_mode": True, "adult_confirmed": True})
        lst = self.c.get("/api/setup/finder", headers=self.h).json()
        self.assertTrue(any(m["id"] == nsfw for m in lst["models"]))
        from tests.drive_helper import token
        dt = token("/api/setup/finder/install", {"ids": [nsfw]}, self.idir, media=True)
        pv = self.c.post("/api/setup/finder/preview", json={"ids": [nsfw], "install_dir": self.idir, "drive_token": dt}, headers=self.h).json()
        self.assertTrue(pv["ok"])
        # switching adult off after approval blocks the install
        self.SV.cfg.update({"adult_mode": False, "adult_confirmed": False})
        started = []
        with mock.patch.object(self.SV.finder_jobs, "start", side_effect=lambda *a, **k: started.append(a) or {"id": "x"}):
            r = self.c.post("/api/setup/finder/install", json={"ids": [nsfw], "install_dir": self.idir, "approved": True,
                                                            "approval_token": pv["approval_token"], "drive_token": dt}, headers=self.h)
            self.assertIn(r.status_code, (400, 403))
        self.assertEqual(started, [])


class TestClassifierWithNsfw(unittest.TestCase):
    def test_classifier_installed_before_nsfw_and_fail_closed(self):
        from jiv import safety_classifier as SF
        idir = tempfile.mkdtemp()
        entry = {"id": "hf:Lykon/DreamShaper", "name": "DreamShaper 8", "kind": "image", "adult_only": True, "size_gb": 2.13,
                 "filename": "dreamshaper_8.safetensors", "url": "https://example.invalid/x.safetensors", "sha256": ""}
        order = []

        class FakeSetup:
            def start_install(self, ids, *a, **k):
                order.append(("setup", list(ids)))
                return {"id": "s1", "status": "done"}
            def cancel(self, jid): return True

        async def fake_download(url, dest, **kw):
            order.append(("download", str(dest)))
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"x" * 2048)

        async def run(ready_after):
            jobs = MF.FinderJobs()
            state = {"ready": False}
            def status(_d):
                return {"ready": state["ready"]}
            def start_and_ready(ids, *a, **k):
                order.append(("setup", list(ids)))
                state["ready"] = ready_after
                return {"id": "s1", "status": "done"}
            fs = FakeSetup(); fs.start_install = start_and_ready
            with mock.patch.object(SF, "status", side_effect=status), \
                 mock.patch.object(MF.SC, "download_file", side_effect=fake_download), \
                 mock.patch.object(MF.SC, "with_safety_dependencies", side_effect=lambda ids, d, adult_enabled=False: ["comfyui", "safety_classifier"]):
                j = jobs.start([entry], idir, {"id": "vram_4"}, "http://127.0.0.1:1", adult_enabled=True, setup_jobs=fs)
                while j["status"] == "running":
                    await asyncio.sleep(0.02)
                return j

        order.clear()
        j = asyncio.run(run(True))
        self.assertEqual(order[0][0], "setup")
        self.assertIn("safety_classifier", order[0][1])
        self.assertEqual(order[1][0], "download")
        self.assertEqual(j["done"], [entry["id"]])

        order.clear()
        j = asyncio.run(run(False))
        self.assertEqual(j["status"], "error")
        self.assertFalse(any(o[0] == "download" for o in order))   # fail closed: no NSFW checkpoint downloaded

    def test_nsfw_refused_when_adult_off_in_job(self):
        idir = tempfile.mkdtemp()
        entry = {"id": "hf:Lykon/DreamShaper", "name": "DreamShaper 8", "kind": "image", "adult_only": True, "size_gb": 2.13,
                 "filename": "dreamshaper_8.safetensors", "url": "https://example.invalid/x.safetensors"}
        async def run():
            jobs = MF.FinderJobs()
            j = jobs.start([entry], idir, {"id": "vram_4"}, "http://127.0.0.1:1", adult_enabled=False, setup_jobs=None)
            while j["status"] == "running":
                await asyncio.sleep(0.02)
            return j
        j = asyncio.run(run())
        self.assertNotEqual(j["status"], "done")
        self.assertFalse((Path(idir) / "ComfyUI" / "models" / "checkpoints" / "dreamshaper_8.safetensors").exists())


class TestPackagingExcludesNonApp(unittest.TestCase):
    def test_screenshots_and_non_app_folders_excluded(self):
        root = Path(tempfile.mkdtemp())
        for rel in ("run.py", "jiv/__init__.py", "screenshots/01.png", ".github/workflows/build-windows.yml", "tests/screenshots/x.txt"):
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"data")
        rels = {r for r, _ in U.iter_app_files(root)}
        self.assertIn("run.py", rels)
        self.assertNotIn("screenshots/01.png", rels)
        self.assertNotIn(".github/workflows/build-windows.yml", rels)
        self.assertIn("tests/screenshots/x.txt", rels)   # only top-level non-app folders

    def test_make_update_output_has_no_screenshots(self):
        import subprocess
        old = Path(tempfile.mkdtemp()); new = Path(tempfile.mkdtemp())
        (old / "jiv").mkdir(); (old / "jiv" / "__init__.py").write_text('__version__ = "1.5.1"\n')
        (new / "jiv").mkdir(); (new / "jiv" / "__init__.py").write_text('__version__ = "1.15.0"\n')
        (new / "screenshots").mkdir(); (new / "screenshots" / "a.png").write_bytes(b"png" * 100)
        out = Path(tempfile.mkdtemp()) / "t.jivupdate"
        subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "tools" / "make_update.py"), "--old", str(old),
                        "--new", str(new), "--version", "1.15.0", "-o", str(out)], check=True, capture_output=True)
        with zipfile.ZipFile(out) as z:
            self.assertFalse(any("screenshots" in n for n in z.namelist()))


if __name__ == "__main__":
    unittest.main()
