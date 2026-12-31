"""Paired model controllers have a shared in-memory demo, isolated from both arms."""

import asyncio
import tempfile
import unittest
from pathlib import Path

from network.api import Controller
from network.experiments import ExperimentError
from network.scenario import dashboard_scenario
from studies.longitudinal.build import build
from studies.longitudinal.run import StudyController


class StudyDemoTest(unittest.IsolatedAsyncioTestCase):
    async def test_tab_switch_does_not_change_an_arm(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg, solo, _ = build(1, 1)
            a, b = [StudyController(folder, data) for data in (cfg, solo)]
            a.select(None)
            b.select(None)
            demo = Controller(folder, dashboard_scenario())
            a.partner, b.partner = b, a
            a.demo = b.demo = demo
            try:
                before = [(c.view_id, c.w.db.total_changes) for c in (a, b)]
                files = set(Path(folder).iterdir())
                self.assertEqual(
                    set((await a.request(None, -1))["study_views"]),
                    {a.view_id, b.view_id},
                )
                state = await a.request(
                    {"op": "start", "view": "fixture"}, -1, "fixture"
                )
                self.assertEqual(state["mode"], "fixture")
                self.assertEqual(state["status"], "running")
                self.assertIsNone(state["experiment"])
                self.assertIsNone(state["rpm"])
                self.assertIsNone(state["knowledge_graph"])
                self.assertNotIn("pair", state)
                self.assertIsNone(demo.w.path)
                self.assertIsNone(a.task)
                self.assertIsNone(b.task)
                self.assertEqual(
                    (await b.request(None, -1, "fixture"))["status"], "running"
                )
                with self.assertRaises(ExperimentError):
                    await a.request({"op": "stop", "view": a.view_id}, 0, "fixture")
                with self.assertRaises(ExperimentError):
                    await a.request({"op": "create", "view": "fixture"}, 0, "fixture")
                await asyncio.sleep(0.1)
                task = demo.task
                await b.request({"op": "stop", "view": "fixture"}, 0, "fixture")
                await asyncio.wait_for(task, 8)
                self.assertFalse(demo.error)
                self.assertGreater(
                    (await a.request(None, -1, "fixture"))["messages"], 0
                )
                report = await b.inspect({"view": "fixture", "kind": "report"})
                self.assertEqual(report["view"], "fixture")
                self.assertEqual(
                    before, [(c.view_id, c.w.db.total_changes) for c in (a, b)]
                )
                self.assertEqual(files, set(Path(folder).iterdir()))
            finally:
                if demo.task:
                    demo.control({"op": "stop"})
                    await demo.task
                for c in (a, b, demo):
                    for world in c.worlds.values():
                        world.close()
