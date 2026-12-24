import json
import tempfile
import unittest
from pathlib import Path

from network.demo import fixture_driver
from network.world import World


class Dialogue(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "test.db"
        self.config = json.loads(Path("network/venue_example.json").read_text())
        for n, a in self.config["agents"].items():
            if a["kind"] == "user":
                a["agenda"] = a["agenda"][:1] if n == "mei" else []
        self.driver = fixture_driver(self.config)

    async def test_resume_and_revision(self):
        with World(self.path, self.config) as w:
            await w.run(self.driver, limit=4)
            self.assertIn("check_in", [m["kind"] for m in w.heads()])
            self.assertEqual(
                w.db.execute("select finished from tasks").fetchone()[0], 0
            )
        with World(self.path) as w:
            await w.run(self.driver, limit=80)
            self.assertEqual(
                w.db.execute("select finished from tasks").fetchone()[0], 1
            )
            rows = list(
                w.db.execute(
                    "select src,kind,body from inbox where kind in ('dialogue','clarify','check_in') order by id"
                )
            )
            self.assertEqual(
                [r["kind"] for r in rows],
                ["dialogue", "clarify", "dialogue", "check_in"] + ["dialogue"] * 4,
            )
            self.assertEqual(rows[0]["body"], "安排布展。")
            self.assertIn("最早", rows[4]["body"])
            self.assertIn("转述", rows[6]["body"])
            self.assertIn("08:45", rows[7]["body"])
            for actor, inputs in w.db.execute("select actor,inputs from turns"):
                v = json.loads(inputs)
                self.assertEqual("private_goal" in v, actor == "mei")
                if v["event"]["kind"] in ("clarify", "check_in"):
                    self.assertNotIn("done", v["targets"])

    async def test_silent_when_assistant_waiting(self):
        async def handle(v):
            if v["event"]["kind"] == "check_in":
                return {"to": "silent", "text": "暂时不想打扰"}, {}
            self.assertNotIn("暂时不想打扰", str(v) if v["role"] != "user" else "")
            return await self.driver(v)

        with World(self.path, self.config) as w:
            await w.run(handle, limit=4)
            w.paused.add("mei")
            # Drain all other lanes while the user's decision is delayed.
            import asyncio

            stop = asyncio.Event()

            async def drain(v):
                result = await handle(v)
                if result[0]["to"] == "wait" and v["pending"] == ["mei"]:
                    stop.set()
                return result

            await asyncio.wait_for(w.run(drain, stop=stop, workers=1), 3)
            w.paused.clear()
            await w.run(handle, limit=80)
            self.assertEqual(
                w.db.execute("select finished from tasks").fetchone()[0], 1
            )
            self.assertEqual(
                w.db.execute(
                    "select count(*) from inbox where kind='check_in'"
                ).fetchone()[0],
                1,
            )
