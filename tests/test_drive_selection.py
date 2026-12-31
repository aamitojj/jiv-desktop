"""Jiv 1.15.1: mandatory drive selection, recommendations, remembered choice, Ollama location and chat."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_TMP = tempfile.mkdtemp(prefix="jiv-drive-test-")
os.environ["JIV_DATA_DIR"] = _TMP

from fastapi.testclient import TestClient  # noqa: E402
from jiv import drives as DR, ollama_location as OL  # noqa: E402
from jiv import server as SV  # noqa: E402

URL = "http://localhost:11434"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="jiv-drive-")
        self.root = Path(self.tmp.name)
        self.folder = str(self.root / "JivAI")
        self.c = TestClient(SV.app, base_url="http://127.0.0.1:8765")
        self.h = {"x-jiv-token": SV.SESSION_TOKEN}
        self.saved = {k: SV.cfg.get(k) for k in ("install_drive_memory", "ollama_models_dir", "media_install_dir", "media_install_dirs", "ollama_url")}
        SV.cfg.update({"install_drive_memory": {}, "ollama_models_dir": "", "media_install_dir": "", "media_install_dirs": [], "ollama_url": URL})
        self.drive = {"path": str(self.root), "label": "Test SSD", "kind": "ssd", "free_gb": 200.0, "total_gb": 500.0,
                      "system": False, "suggested_dir": self.folder, "writable": True}
        if sys.platform.startswith("linux"):
            self.drive["device"] = os.stat(self.root).st_dev
        self.running = False
        self.patches = [
            mock.patch.object(DR, "fixed_drives", side_effect=lambda: [dict(self.drive)]),
            mock.patch.object(SV.OM, "version", side_effect=self.version),
            mock.patch.object(SV.OM, "list_models", new=mock.AsyncMock(return_value=[])),
            mock.patch.object(OL, "_default_dir", side_effect=lambda running=False: str(self.root / "old-models")),
            mock.patch.object(SV.SC, "classify_tier", return_value={"id": "cpu_only", "label": "cpu"}),
        ]
        for p in self.patches:
            p.start()
        OL.MANAGED.clear()
        SV.OM.JOBS.clear()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        SV.cfg.update(self.saved)
        OL.MANAGED.clear()
        SV.OM.JOBS.clear()
        self.tmp.cleanup()

    async def version(self, url):
        return "test" if self.running else None

    def post(self, path, body):
        return self.c.post(path, json=body, headers=self.h)

    def select(self, endpoint, request, **kw):
        o = self.post("/api/drives/options", {"endpoint": endpoint, "request": request})
        self.assertEqual(o.status_code, 200, o.text)
        token = o.json()["token"]
        body = {"token": token, "drive": self.drive["path"], "folder": self.folder, **kw}
        return token, self.post("/api/drives/select", body)


def drives():
    return [
        {"path": "/c", "label": "Windows", "kind": "ssd", "free_gb": 40, "total_gb": 256, "system": True, "suggested_dir": "/c/JivAI"},
        {"path": "/d", "label": "Fast", "kind": "ssd", "free_gb": 120, "total_gb": 512, "system": False, "suggested_dir": "/d/JivAI"},
        {"path": "/e", "label": "Archive", "kind": "hdd", "free_gb": 900, "total_gb": 1000, "system": False, "suggested_dir": "/e/JivAI"},
        {"path": "/f", "label": "Small", "kind": "ssd", "free_gb": 2, "total_gb": 64, "system": False, "suggested_dir": "/f/JivAI"},
    ]


class TestRecommendation(unittest.TestCase):
    def test_recommends_ssd_with_most_free_space_that_fits(self):
        r = DR.evaluate(drives(), 5)
        self.assertEqual(r["recommended"], "/d")
        self.assertEqual([d["path"] for d in r["drives"] if d["recommended"]], ["/d"])

    def test_recommendation_includes_buffer(self):
        ds = drives()
        ds[1]["free_gb"] = 5.2      # model itself fits, buffer doesn't
        r = DR.evaluate(ds, 5)
        self.assertEqual(r["recommended"], "/c")

    def test_falls_back_when_no_ssd_fits(self):
        self.assertEqual(DR.evaluate(drives(), 300)["recommended"], "/e")
        self.assertEqual(DR.evaluate(drives(), 5000)["recommended"], "")

    def test_too_small_drives_are_disabled(self):
        r = DR.evaluate(drives(), 5)
        rows = {d["path"]: d for d in r["drives"]}
        self.assertTrue(rows["/f"]["disabled"])
        self.assertIn("Not enough space", rows["/f"]["reason"])
        self.assertFalse(rows["/d"]["disabled"])

    def test_warns_about_low_system_drive(self):
        ds = drives()
        ds[0]["free_gb"] = 8
        r = DR.evaluate(ds, 1)
        rows = {d["path"]: d for d in r["drives"]}
        self.assertIn("System drive is low", rows["/c"]["warning"])
        self.assertEqual(rows["/d"]["warning"], "")

    def test_remembered_choice_is_preselected(self):
        r = DR.evaluate(drives(), 5, {"drive": "/e", "folder": "/e/Models"})
        self.assertTrue(r["remembered"])
        self.assertEqual((r["selected"], r["folder"]), ("/e", "/e/Models"))
        self.assertEqual(r["recommended"], "/d")

    def test_unavailable_remembered_choice_falls_back(self):
        r = DR.evaluate(drives(), 5, {"drive": "/f", "folder": "/f/Models"})
        self.assertFalse(r["remembered"])
        self.assertEqual(r["selected"], "/d")
        self.assertTrue(r["memory_warning"])


class TestInstallGate(Base):
    def test_every_install_route_refuses_without_drive_choice(self):
        with mock.patch.object(SV.setup_jobs, "start_install") as setup, \
             mock.patch.object(SV.finder_jobs, "start") as finder, \
             mock.patch.object(SV.OM, "start") as om, \
             mock.patch.object(SV.LANG, "install", new=mock.AsyncMock()) as lang:
            lid = next(iter(SV.LANG.RUNTIMES))
            requests = [
                ("/api/setup/center/install", {"items": ["img_sd15"], "install_dir": self.folder}),
                ("/api/setup/center/install", {"recommended": True, "items": []}),
                ("/api/setup/center/safety", {"automatic": True}),
                ("/api/setup/center/faceswap", {}),
                ("/api/setup/finder/preview", {"ids": ["ollama:tinydolphin"]}),
                ("/api/setup/finder/install", {"ids": ["ollama:tinydolphin"], "approved": True, "install_dir": self.folder}),
                ("/api/ollama/pull", {"model": "qwen2.5:0.5b", "approved": True}),
                ("/api/ollama/install", {"method": "installer", "approved": True}),
                ("/api/languages/install", {"id": lid, "approved": True}),
            ]
            SV.cfg.update({"install_drive_memory": {"drive": self.drive["path"], "folder": self.folder}})
            for path, body in requests:
                r = self.post(path, body)
                self.assertEqual(r.status_code, 403, (path, r.text))
                self.assertTrue(r.json().get("needs_drive"), (path, r.text))
            setup.assert_not_called(); finder.assert_not_called(); om.assert_not_called(); lang.assert_not_called()

    def test_selection_alone_is_not_final_confirmation(self):
        req = {"enhancer": False, "only_enhancer": False}
        token, sel = self.select("/api/setup/center/faceswap", req)
        self.assertEqual(sel.status_code, 200, sel.text)
        with mock.patch.object(SV.setup_jobs, "start_install", return_value={"id": "j"}) as start, \
             mock.patch.object(SV.FS, "reset"):
            r = self.post("/api/setup/center/faceswap", {**req, "drive_token": token})
            self.assertEqual(r.status_code, 403)
            start.assert_not_called()
            c = self.post("/api/drives/confirm", {"token": token, "confirmed": True})
            self.assertEqual(c.status_code, 200, c.text)
            # can't use the token for a different selection
            r = self.post("/api/setup/center/faceswap", {"enhancer": True, "drive_token": token})
            self.assertEqual(r.status_code, 403)
            r = self.post("/api/setup/center/faceswap", {**req, "drive_token": token})
            self.assertTrue(r.json()["ok"], r.text)
            self.assertEqual(start.call_args.args[1], self.folder)
            self.assertEqual(SV.cfg.get("media_install_dir"), self.folder)
            # one-time
            r = self.post("/api/setup/center/faceswap", {**req, "drive_token": token})
            self.assertEqual(r.status_code, 403)

    def test_remembered_choice_preselects_but_still_asks_and_resets(self):
        req = {"items": ["img_upscaler"], "recommended": False}
        token, sel = self.select("/api/setup/center/install", req, remember=True)
        self.assertEqual(sel.status_code, 200, sel.text)
        self.assertFalse(SV.cfg.get("install_drive_memory"))   # saved only when install starts
        self.post("/api/drives/confirm", {"token": token, "confirmed": True})
        plan = SV.SC.build_plan(hw={"ram_total_gb": 8}, gpus=[], install_dir=self.folder)
        with mock.patch.object(SV.setup_jobs, "start_install", return_value={"id": "j"}) as start, \
             mock.patch.object(SV.SC, "build_plan", return_value=plan):
            r = self.post("/api/setup/center/install", {**req, "drive_token": token})
            self.assertTrue(r.json()["ok"], r.text)
            start.assert_called_once()
        again = self.post("/api/drives/options", {"endpoint": "/api/setup/center/install", "request": req}).json()
        self.assertTrue(again["remembered"])
        self.assertEqual(again["selected"], self.drive["path"])
        self.assertEqual(again["folder"], self.folder)
        r = self.post("/api/setup/center/install", req)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.get("/api/drives/memory", headers=self.h).json()["remembered"]["folder"], self.folder)
        self.post("/api/drives/reset", {})
        again = self.post("/api/drives/options", {"endpoint": "/api/setup/center/install", "request": req}).json()
        self.assertFalse(again["remembered"])

    def test_server_refuses_too_small_drive(self):
        self.drive["free_gb"] = 1
        token, sel = self.select("/api/setup/center/install", {"items": ["img_sd15"]})
        self.assertEqual(sel.status_code, 400)
        self.assertIn("Not enough free space", sel.json()["error"])

    def test_rejects_relative_folder(self):
        token, sel = self.select("/api/setup/center/install", {"items": ["img_sd15"]}, folder="relative/folder")
        self.assertEqual(sel.status_code, 400)

    def test_folder_picker_lists_directories(self):
        (self.root / "Models").mkdir()
        (self.root / "file.txt").write_text("x")
        r = self.post("/api/drives/browse", {"drive": self.drive["path"], "folder": str(self.root)}).json()
        self.assertTrue(r["ok"], r)
        self.assertIn("Models", [f["name"] for f in r["folders"]])
        self.assertNotIn("file.txt", [f["name"] for f in r["folders"]])


class TestOllamaLocation(Base):
    def fake_start(self):
        self.started = []
        self.procs = {}
        home = self.root / "home"
        home.mkdir(exist_ok=True)
        envp = mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home), "OLLAMA_MODELS": str(self.root / "old-models")})
        envp.start()
        self.addCleanup(envp.stop)
        test = self

        def popen(args, **kw):
            test.started.append((args, kw.get("env", {})))
            test.running = True
            proc = mock.Mock()
            proc.pid = 424240 + len(test.started)
            test.procs[proc.pid] = True
            return proc

        def identity(pid):
            return "start" if test.procs.get(pid) else ""

        def stop():
            test.running = False
            test.procs.clear()
            OL.MANAGED.clear()

        for p in (
            mock.patch.object(SV.OM, "find_binary", return_value="/fake/ollama"),
            mock.patch.object(SV.OM.subprocess, "Popen", side_effect=popen),
            mock.patch.object(OL, "identity", side_effect=identity),
            mock.patch.object(OL, "stop_managed", side_effect=stop),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.stop_mock = OL.stop_managed

    def make_old(self):
        old = self.root / "old-models"
        (old / "blobs").mkdir(parents=True)
        (old / "blobs" / "sha256-abc").write_bytes(b"weights")
        m = old / "manifests" / "registry.ollama.ai" / "library" / "tiny"
        m.mkdir(parents=True)
        (m / "latest").write_text('{"layers":[]}')
        (old / "keep.txt").write_text("unrelated")
        return old

    def test_pull_sets_ollama_models_and_keeps_existing_models(self):
        self.fake_start()
        old = self.make_old()
        req = {"model": "qwen2.5:0.5b", "approved": True}
        token, sel = self.select("/api/ollama/pull", req)
        self.assertEqual(sel.status_code, 200, sel.text)
        self.post("/api/drives/confirm", {"token": token, "confirmed": True})

        async def fake_pull(j, url, model):
            self.assertTrue(self.running)
            j["status"] = "done"

        jobs = []
        with mock.patch.object(SV.OM, "pull_job", side_effect=fake_pull):
            with TestClient(SV.app, base_url="http://127.0.0.1:8765") as c:
                r = c.post("/api/ollama/pull", json={**req, "drive_token": token}, headers=self.h)
                self.assertEqual(r.status_code, 200, r.text)
                import time
                for _ in range(100):
                    j = SV.OM.JOBS[r.json()["id"]]
                    if j["status"] != "running":
                        break
                    time.sleep(0.02)
                jobs.append(j)
        self.assertEqual(jobs[0]["status"], "done", jobs[0])
        dest = str(Path(self.folder) / "ollama" / "models")
        self.assertEqual(self.started[-1][1]["OLLAMA_MODELS"], dest)
        self.assertEqual(SV.cfg.get("ollama_models_dir"), dest)
        self.assertTrue((old / "blobs" / "sha256-abc").exists())

    def test_user_managed_ollama_is_not_stopped(self):
        self.fake_start()
        self.running = True
        with mock.patch.object(OL, "_linux_server", return_value=(None, None)):
            token, sel = self.select("/api/ollama/pull", {"model": "qwen2.5:0.5b", "approved": True})
            self.assertEqual(sel.status_code, 400)
            self.assertIn("Jiv did not start it", sel.json()["error"])
            with self.assertRaises(DR.DriveError):
                asyncio.run(OL.apply(URL, OL.target(self.folder)))
            self.stop_mock.assert_not_called()
            self.assertEqual(self.started, [])
            current = str(self.root / "old-models")
            Path(current).mkdir()
            token, sel = self.select("/api/ollama/pull", {"model": "qwen2.5:0.5b", "approved": True},
                                     folder=current, use_current=True)
            self.assertEqual(sel.status_code, 200, sel.text)
            self.assertEqual(sel.json()["ollama_dir"], current)

    def test_confirmed_move_switches_managed_server(self):
        self.fake_start()
        old = self.make_old()

        async def run():
            await SV.OM.ensure_running(URL)
            dest = OL.target(self.folder)
            with self.assertRaises(DR.DriveError):
                await OL.apply(URL, dest, move=True, move_confirmed=False)
            self.assertTrue(old.exists())
            return await OL.apply(URL, dest, move=True, move_confirmed=True)

        r = asyncio.run(run())
        dest = Path(OL.target(self.folder))
        self.assertTrue(r["moved"])
        self.assertEqual((dest / "blobs" / "sha256-abc").read_bytes(), b"weights")
        self.assertFalse((old / "blobs" / "sha256-abc").exists())
        self.assertTrue((old / "keep.txt").exists())
        self.assertEqual(len(self.started), 2)
        self.assertEqual(self.started[-1][1]["OLLAMA_MODELS"], str(dest))

    def test_move_conflict_changes_nothing(self):
        self.fake_start()
        old = self.make_old()
        dest = Path(OL.target(self.folder))
        (dest / "blobs").mkdir(parents=True)
        (dest / "blobs" / "sha256-abc").write_bytes(b"different")
        with self.assertRaises(DR.DriveError):
            asyncio.run(OL.apply(URL, str(dest), move=True, move_confirmed=True))
        self.assertEqual((old / "blobs" / "sha256-abc").read_bytes(), b"weights")
        self.assertEqual(self.started, [])


class TestChat(Base):
    def test_chat_asks_for_drive_before_installing(self):
        a = SV.db.main_agent()
        conv = SV.db.create_conv(a["id"], "install test")
        SV.db.add_msg(conv["id"], "user", "Install qwen2.5:3b")
        events = []

        async def emit(e):
            events.append(e)

        with mock.patch.object(SV.setup_jobs, "start_install") as start, \
             mock.patch.object(SV.OM, "start") as om:
            reply = asyncio.run(SV.runner.run({**a, "model": a.get("model") or "test"}, conv["id"], emit))
        start.assert_not_called(); om.assert_not_called()
        cards = [e for e in events if e["type"] == "drive_install"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["install"]["request"]["items"], ["chat_qwen3b"])
        self.assertIn("Which drive", reply)
        saved = SV.db.msgs(conv["id"])[-1]
        self.assertEqual(saved["meta"]["drive_install"]["endpoint"], "/api/setup/center/install")

    def test_chat_install_works_before_any_model_is_selected(self):
        a = SV.db.main_agent()
        conv = SV.db.create_conv(a["id"], "first install")
        SV.db.add_msg(conv["id"], "user", "install tinydolphin")
        events = []

        async def emit(e):
            events.append(e)
        with mock.patch.object(SV.runner, "conn", return_value=(URL + "/v1", "", "")):
            asyncio.run(SV.runner.run(a, conv["id"], emit))
        self.assertTrue(any(e["type"] == "drive_install" for e in events))

    def test_agent_tool_cannot_bypass_drive_choice(self):
        a = dict(SV.db.main_agent())
        a["tools"] = ["*"]
        events = []

        async def emit(e):
            events.append(e)
        with mock.patch.object(SV.T, "TOOLS", {**SV.T.TOOLS, "run_shell": (mock.AsyncMock(), *SV.T.TOOLS["run_shell"][1:])}):
            res = asyncio.run(SV.runner.call_tool(a, {"id": "1", "name": "run_shell", "arguments": {"command": "ollama pull llama3.2:1b"}}, emit, 0))
            SV.T.TOOLS["run_shell"][0].assert_not_called()
        self.assertIn("DENIED", res)
        self.assertTrue(any(e["type"] == "drive_install" for e in events))

    def test_non_install_chat_is_not_intercepted(self):
        from jiv import chat_install as CI
        for text in ("How do I install llama3?", "download this file", "don't install llama3", "install python", "get me a model answer"):
            self.assertIsNone(CI.parse(text, SV.cfg), text)


if __name__ == "__main__":
    unittest.main()
