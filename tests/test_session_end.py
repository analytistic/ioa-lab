import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from network.api import Controller
from network.experiments import ExperimentError
from network.drivers import for_world


class OnePass(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cfg = json.loads(Path("network/console.json").read_text())
        for a in cfg["agents"].values():
            if "projects" in a:
                a["pause"] = 0
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.c = Controller(directory, cfg)
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])

    async def test_demo_then_new_demo(self):
        c = self.c
        with patch("network.api.random.uniform", return_value=0):
            c.control({"op": "start"})
            await asyncio.wait_for(c.task, 6)
            self.assertFalse(c.error)
            self.assertTrue(c.state(0)["completed"])
            self.assertTrue(
                all(n["done"] == 4 for n in c.state(0)["nodes"] if "agenda" in n)
            )
            self.assertFalse(
                any(n.get("initiative", {}).get("next") for n in c.state(0)["nodes"])
            )
            self.assertFalse(
                c.w.db.execute("select 1 from tasks where finished=0").fetchone()
            )
            c.control({"op": "start"})
            self.assertFalse(c.state(0)["completed"])
            c.control({"op": "stop"})
            await c.task

    async def test_auto_end_stop_and_resume_with_retry(self):
        c = self.c
        c.control({"op": "create"})
        w = c.w
        tries = 0

        async def fake(view):
            nonlocal tries
            tries += 1
            if tries == 1:
                raise ValueError("temporary")
            if "done" in view["targets"]:
                to = "done"
            elif view["role"] == "user":
                to = w.pa[view["name"]]
            else:
                to = w.agents[view["name"]]["owner"]
            return dict(to=to, text="ok"), {}

        with (
            patch("network.api.configured", return_value=True),
            patch("network.api.for_world", return_value=fake),
            patch("network.storage.backoff", return_value=(1, 0)),
        ):
            c.control({"op": "start"})
            async with asyncio.timeout(3):
                while w.tick < 15:
                    await asyncio.sleep(0.001)
            if c.task:
                c.control({"op": "stop"})
                await c.task
                self.assertFalse(c.state(0)["completed"])
                c.control({"op": "start"})
                await asyncio.wait_for(c.task, 6)
        self.assertFalse(c.error)
        final = json.loads(w.db.execute("select data from final_report").fetchone()[0])
        self.assertTrue(final["completed"])
        self.assertEqual(
            sum(o["completed"] for o in final["owners"] if o["owner"] in w.pa), 16
        )
        self.assertFalse(w.active)
        with self.assertRaises(ExperimentError):
            c.control({"op": "start"})

    async def test_already_started_repeat(self):
        c = self.c
        w = c.w
        await w.run(for_world(w))
        with w.db:
            w.release(True)
        self.assertFalse(w.completed())
        await asyncio.wait_for(w.run(for_world(w), experiment=True), 4)
        self.assertTrue(w.completed())
        rows = c.report()["owners"]
        self.assertEqual(sum(r["excluded"] for r in rows), 4)
        self.assertEqual(sum(r["completed"] for r in rows if r["owner"] in w.pa), 16)
        self.assertEqual(
            w.db.execute(
                "select count(*) from observations where kind='excluded'"
            ).fetchone()[0],
            4,
        )
