import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from network.api import Controller
from network.experiments import ExperimentError
from network.ray_pool import RayPool, Worker


class ResourceControls(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.cfg = json.loads(Path("network/venue_example.json").read_text())
        self.c = Controller(
            self.folder.name, self.cfg, ray_workers=2, worker_concurrency=6
        )
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])

    async def test_settings_follow_experiment_and_validate(self):
        c = self.c
        data = dict(op="workers", view="fixture", workers=4, concurrency=3)
        with self.assertRaises(ExperimentError):
            c.control(data)
        c.select(None)
        with self.assertRaises(ExperimentError):
            c.control(data)
        data.update(view=c.view_id)
        for field, invalid in (
            ("workers", 0),
            ("workers", 65),
            ("workers", True),
            ("concurrency", 57),
            ("concurrency", 1.5),
        ):
            with self.assertRaises(ExperimentError):
                c.control({**data, field: invalid})
        state = await c.request(data, 0)
        self.assertGreater(state["resources"]["total"], 0)
        self.assertGreater(state["resources"]["driver"]["rss"], 0)
        self.assertEqual(state["worker_config"]["workers"], 4)
        c.select(None)
        self.assertEqual(c.worker_config.concurrency, 6)
        c.select(data["view"])
        self.assertEqual(c.worker_config.concurrency, 3)
        self.assertEqual(c.worker_config.workers, 4)
        self.assertEqual(
            c.w.db.execute("select count(*) from worker_changes").fetchone()[0], 1
        )

    async def test_live_limit_control(self):
        c = self.c
        c.select(None)
        c.w.executors = pool = RayPool(1)
        pool.workers.append(Worker(None, 9999999))
        c.stop = asyncio.Event()
        c.task = asyncio.current_task()
        data = dict(op="workers", view=c.view_id, workers=1, concurrency=4)
        try:
            c.control(data)
            self.assertEqual(pool.target.concurrency, 4)
            self.assertEqual(
                c.w.db.execute("select reason from worker_changes").fetchone()[0],
                "live",
            )
            c.stop.set()
            with self.assertRaises(ExperimentError):
                c.control(data)
        finally:
            c.w.executors = None
            c.task = None
