import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from network import workspace
from network.api import Controller
from network.drivers import for_world, prompt
from network.world import World


class IndependentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = json.loads(Path("network/console.json").read_text())

    async def test_users_paused_continuous_and_restart(self):
        db = self.dir / "network.db"
        for agent in self.cfg["agents"].values():
            if "projects" in agent:
                agent["pause"] = 0
        with World(db, self.cfg) as w:
            w.paused.update(w.pa)
            await w.run(for_world(w), limit=7, continuous=True)
            self.assertEqual(
                w.db.execute("select count(*) from tasks").fetchone()[0], 3
            )
        with World(db) as w:
            w.paused.update(w.pa)
            await w.run(for_world(w), limit=110, continuous=True)
            counts = dict(
                w.db.execute(
                    "SELECT owner,count(*) FROM tasks WHERE finished=1 GROUP BY owner"
                )
            )
            self.assertEqual(
                set(counts),
                {"business_analyst", "travel_researcher", "restaurant_researcher"},
            )
            for actor, completed in counts.items():
                self.assertGreaterEqual(completed, 3)
                ctx = w.context(actor, "main")
                self.assertTrue(ctx["private_memory"])
                self.assertTrue(ctx["shared_memory"])
                self.assertTrue(w.history(actor, actor))
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM failures").fetchone()[0], 0
            )
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM inbox WHERE kind IN ('start','owner_query','check_in','dialogue')"
                ).fetchone()[0],
                0,
            )

    async def test_can_answer_while_doing_own_work(self):
        # Block the local worker until a peer receives an answer on the same node.
        c = Controller(self.dir, self.cfg)
        with c.w as w:
            w.paused.update(w.pa)
            stop = asyncio.Event()
            started = asyncio.Event()
            received = asyncio.Event()
            play = for_world(w)
            seen = {}

            async def decide(v):
                if v["name"] == "restaurant_researcher":
                    if "initiative" in v and v["event"]["kind"] == "initiative":
                        seen["own"] = v
                        started.set()
                        await received.wait()
                    if v.get("original_request"):
                        await started.wait()
                        seen["remote"] = v
                        state = next(
                            n for n in c.state(0)["nodes"] if n["id"] == v["name"]
                        )
                        own, remote = state["activity"]
                        self.assertEqual((own["slot"], remote["slot"]), (0, 1))
                        self.assertEqual(remote["peer"], v["original_request"]["src"])
                        self.assertEqual(
                            [own["phase"], remote["phase"]], ["demo", "demo"]
                        )
                        self.assertTrue(state["initiative"]["active"])
                        self.assertEqual(state["remote_active"], 1)
                        self.assertFalse(state["owner_active"])
                if (
                    v["name"] == "business_analyst"
                    and v["event"]["src"] == "restaurant_researcher"
                    and v["event"]["kind"] == "reply"
                ):
                    received.set()
                    stop.set()
                return await play(v)

            async with asyncio.timeout(10):
                await w.run(decide, continuous=True, stop=stop)
            self.assertTrue(received.is_set())
            main, remote = seen["own"], seen["remote"]
            self.assertNotIn("initiative", remote)
            self.assertNotIn("done", remote["targets"])
            self.assertNotIn("ask_owner", remote["targets"])
            self.assertNotEqual(
                main["session"]["contextId"], remote["session"]["contextId"]
            )
            self.assertEqual(
                workspace.volume(str(self.dir), main),
                workspace.volume(str(self.dir), remote),
            )

    async def test_model_view_and_pause_cycle(self):
        with World(self.dir / "test.db", self.cfg, backend="model") as w:
            w.paused.update(w.pa)
            w.paused.add("travel_researcher")
            with w.db:
                w.release(True)
            self.assertNotIn("travel_researcher", [m["dst"] for m in w.heads()])
            w.paused.remove("travel_researcher")
            calls = []

            async def decide(v):
                self.assertIn("initiative", v)
                self.assertIn("initiative.goal", prompt(v)[0]["content"])
                self.assertNotIn("fixture_step", v)
                self.assertNotIn("private_goal", v)
                self.assertNotIn("clarify", v["targets"])
                self.assertFalse(set(w.pa).intersection(v["targets"]))
                calls.append(v["name"])
                return {"to": "done", "text": "Private result"}, {}

            await w.run(decide, limit=3, continuous=True)
            self.assertCountEqual(
                calls,
                ["business_analyst", "travel_researcher", "restaurant_researcher"],
            )
            self.assertEqual(
                w.context("travel_researcher", "main")["private_memory"],
                ["Private result"],
            )
            self.assertFalse(w.context("travel_researcher", "main")["shared_memory"])
            with w.db:
                w.release(True)
            self.assertFalse(w.heads())
            with self.assertRaises(ValueError):
                w.add(dict(id="manual", user="travel_researcher", request="wrong role"))
