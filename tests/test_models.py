import asyncio
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from network.api import Controller
from network.drivers import for_world
from network.experiments import ExperimentError
from network.models import Catalog


class ModelProfiles(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                IOA_MODEL="hy4",
                IOA_DOCKER="0",
                IOA_BASE_URL="https://example.org/v1",
                IOA_API_KEY="environment-key",
            )
        )
        config = json.loads(Path("network/console.json").read_text())
        self.c = Controller(self.directory, config)
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])
        self.c.control(dict(op="create"))
        self.cfg = dict(
            op="model_profile",
            view=self.c.view_id,
            model="hy4",
            url="https://suite.example/v1",
            enabled=True,
            key="profile-key",
            max_tokens=32000,
            reasoning_effort="high",
        )

    def test_saved_only_on_server_and_no_cross_host_key_reuse(self):
        c = self.c
        c.control(self.cfg)
        cfg = dict(self.cfg, key="", revision=1)
        with self.assertRaises(ExperimentError):
            c.control(dict(cfg, url="https://another.example/v1"))
        with self.assertRaises(ExperimentError):
            c.control(dict(cfg, url="http://remote.example/v1", key="key"))
        with self.assertRaises(ExperimentError):
            c.control(dict(cfg, thinking_budget=42))
        with self.assertRaises(ExperimentError):
            c.control(dict(cfg, revision=0))
        c.control(dict(cfg, reasoning_effort="no_think"))
        c.control(dict(op="create"))
        reloaded = Catalog(self.directory)
        self.assertEqual(reloaded.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(reloaded.get("hy4").key, "profile-key")
        self.assertEqual(reloaded.get("hy4-flash").key, "environment-key")
        self.assertEqual(reloaded.get("hy4").reasoning_effort, "no_think")
        public = json.dumps([c.state(-1), c.report(), list(c.w.db.iterdump())])
        self.assertNotIn("profile-key", public)
        self.assertNotIn("environment-key", public)

    def test_disable_and_select(self):
        c = self.c
        c.task = True
        with self.assertRaises(ExperimentError):
            c.control(dict(self.cfg, enabled=False))
        c.control(dict(self.cfg, enabled=False, replacement="hy4-flash"))
        self.assertEqual(set(c.models().values()), {"hy4-flash"})
        with self.assertRaises(ExperimentError):
            c.control(dict(op="node_model", node="lin", value="hy4", view=c.view_id))
        c.control(dict(self.cfg, revision=1, apply_all=True))
        self.assertEqual(set(c.models().values()), {"hy4"})

    async def test_inflight_uses_original_profile_and_tool_continuation_refreshes(self):
        c = self.c
        c.control(self.cfg)
        w = c.w
        w.paused.update(n for n in w.agents if n not in ("lin", "pa_lin"))
        w.rate.set_limit(240)
        first = threading.Event()
        release = threading.Event()
        actual = []

        def generate(adapter, model, messages, *, capture, profile):
            actual.append(
                (profile.url, profile.key, profile.max_tokens, profile.reasoning_effort)
            )
            if len(actual) == 1:
                a = dict(to="pa_lin", text="hello")
            elif len(actual) == 2:
                first.set()
                if not release.wait(4):
                    raise RuntimeError()
                a = dict(to="memory_search", text="hello")
            else:
                a = dict(to="lin", text="ok")
            capture["output"] = json.dumps(a)
            return a, {}

        with patch("harness.generate", side_effect=generate):
            task = asyncio.create_task(w.run(for_world(w), limit=2))
            try:
                self.assertTrue(await asyncio.to_thread(first.wait, 2))
                await c.request(
                    dict(
                        self.cfg,
                        revision=1,
                        key="second-key",
                        url="https://next.example/v1",
                        max_tokens=4000,
                        reasoning_effort="no_think",
                    ),
                    -1,
                )
            finally:
                release.set()
                await asyncio.wait_for(task, 3)
        self.assertEqual(
            actual,
            [("https://suite.example/v1", "profile-key", 32000, "high")] * 2
            + [("https://next.example/v1", "second-key", 4000, "no_think")],
        )
        generations = [
            json.loads(r[0])
            for r in w.db.execute("select generation from model_calls order by id")
        ]
        self.assertEqual([g["revision"] for g in generations], [1, 1, 2])
        self.assertNotIn("second-key", str(list(w.db.iterdump())))


class DotenvStorage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "runs" / "dashboard"
        self.directory.mkdir(parents=True)
        self.path = self.root / ".env"
        self.legacy = self.directory / ".models.json"
        self.enterContext(patch("network.models.ROOT", self.root))
        self.enterContext(
            patch.dict(os.environ, IOA_MODEL="", IOA_API_KEY="", IOA_BASE_URL="")
        )
        self.cfg = {
            "model": "Suite/model-1",
            "enabled": True,
            "url": "https://suite.example/v1",
            "key": "test-secret-first",
            "max_tokens": 32768,
        }

    def test_project_single_file_and_public_state(self):
        original = "# preserve\nOTHER_VAR='test # data'\n"
        self.path.write_text(original)
        catalog = Catalog.project()
        cfg = json.loads(Path("network/console.json").read_text())
        controller = Controller(self.directory, cfg, catalog=catalog)
        self.addCleanup(lambda: [w.close() for w in controller.worlds.values()])
        controller.select(None)
        controller.control(dict(self.cfg, op="model_profile", view=controller.view_id))
        controller.control(
            dict(
                self.cfg,
                op="model_profile",
                view=controller.view_id,
                model="Suite-model-1",
                key="test-secret-other",
                url="https://second.example/v1",
            )
        )
        self.assertTrue(controller.ready())
        self.assertTrue(self.path.read_text().startswith(original))
        self.assertEqual(catalog.path, self.root / ".env")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(list(self.root.rglob(".env")), [self.path])
        self.assertEqual(
            Catalog.project().get("Suite/model-1").key, "test-secret-first"
        )
        self.assertEqual(
            Catalog.project().get("Suite-model-1").key, "test-secret-other"
        )
        public = json.dumps(
            [
                controller.state(-1),
                controller.report(),
                list(controller.w.db.iterdump()),
            ]
        )
        self.assertNotIn("test-secret-", public)
        self.assertNotIn("test-secret-", repr(catalog.get("Suite/model-1")))
        for p in self.root.rglob("*"):
            if p.is_file() and p != self.path:
                self.assertNotIn(b"test-secret-", p.read_bytes(), p.name)

    def test_migrate_then_rotate_without_copy(self):
        original = dict(self.cfg, revision=3, thinking_budget=None, reasoning_effort="")
        self.legacy.write_text(json.dumps({self.cfg["model"]: original}))
        result = Catalog.project()
        profile = result.get(self.cfg["model"])
        self.assertEqual(profile.key, self.cfg["key"])
        self.assertEqual(profile.max_tokens, 32768)
        self.assertEqual(profile.revision, 3)
        self.assertFalse(self.legacy.exists())
        result.save(dict(self.cfg, revision=3, key="test-secret-next"))
        self.assertNotIn("test-secret-first", self.path.read_text())
        self.assertEqual(
            Catalog.project().get(self.cfg["model"]).key, "test-secret-next"
        )
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [self.path])

    def test_env_defaults_are_endpoint_bound(self):
        self.path.write_text(
            "IOA_MODEL=hy4\nIOA_BASE_URL=https://example.org/v1\nIOA_API_KEY=test-secret-default\n"
        )
        c = Catalog.project()
        self.assertTrue(c.ready(["hy4"]))
        self.assertEqual(c.default(), "hy4")
        self.assertEqual(c.get("hy4").key, "test-secret-default")
        c.save(dict(self.cfg, model="hy4", url="https://example.org/v1", key=""))
        self.assertEqual(self.path.read_text().count("test-secret-default"), 1)
        self.assertEqual(Catalog.project().get("hy4").key, "test-secret-default")
        with patch.dict(os.environ, IOA_BASE_URL="https://other.example/v1"):
            self.assertFalse(Catalog.project().get("hy4-flash").key)
        self.assertFalse(os.environ.get("IOA_API_KEY"))

    def test_external_edits_and_write_failure(self):
        c = Catalog.project()
        c.save(self.cfg)
        original = self.path.read_bytes()
        with (
            patch("network.model_env.os.fsync", side_effect=[OSError(), None]),
            self.assertRaises(ExperimentError),
        ):
            c.save(dict(self.cfg, revision=1, key="test-secret-next"))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(c.get(self.cfg["model"]).revision, 1)
        other = Catalog.project()
        other.save(dict(self.cfg, revision=1, key="different-test"))
        with self.assertRaises(ExperimentError):
            c.save(dict(self.cfg, revision=1))
        self.assertEqual(Catalog.project().get(self.cfg["model"]).key, "different-test")

    def test_reject_link_and_invalid_env(self):
        target = self.root / "keep"
        target.write_text("unchanged")
        self.path.symlink_to(target)
        with self.assertRaises(ExperimentError):
            Catalog.project()
        self.assertEqual(target.read_text(), "unchanged")
        self.path.unlink()
        self.path.write_text("IOA_PROFILE_1_API_KEY='test-secret-disallowed'\n")
        with self.assertRaises(ExperimentError) as caught:
            Catalog.project()
        self.assertNotIn("test-secret", str(caught.exception))
