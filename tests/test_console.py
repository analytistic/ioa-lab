import json
import tempfile
import unittest
from pathlib import Path

from network.api import Controller
from network.drivers import for_world


class ConsoleTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        config = json.loads(Path("network/console.json").read_text())
        self.controller = Controller(directory, config)
        self.addCleanup(lambda: [w.close() for w in self.controller.worlds.values()])

    async def test_dashboard_uses_memory_only_for_demo(self):
        c = self.controller
        await c.w.run(for_world(c.w), limit=36)
        self.assertGreater(c.state(0)["messages"], 0)
        self.assertEqual(c.w.db.execute("PRAGMA database_list").fetchone()[2], "")
        self.assertEqual(list(c.directory.iterdir()), [])
        c.control({"op": "mode", "mode": "model"})
        c.w.add({"id": "keep", "user": "zhou", "request": "核对订单"})
        self.assertTrue((c.directory / "model.db").exists())
        for w in c.worlds.values():
            w.close()
        restored = Controller(c.directory, c.config)
        self.addCleanup(lambda: [w.close() for w in restored.worlds.values()])
        self.assertEqual(restored.state(0)["messages"], 0)
        self.assertEqual(restored.w.tick, 0)
        restored.control({"op": "mode", "mode": "model"})
        self.assertEqual(
            restored.w.db.execute("SELECT id FROM tasks").fetchone()[0], "keep"
        )
        self.assertFalse(any(c.directory.glob("fixture*")))

    async def test_same_network_separate_histories(self):
        c = self.controller
        initial = c.state(0)["nodes"]
        self.assertEqual(len(initial), 15)
        counts = {n["id"]: len(n["agenda"]) for n in initial if "agenda" in n}
        self.assertEqual(counts, {"lin": 4, "wu": 4, "lu": 4, "zhou": 4})
        await c.w.run(for_world(c.w), limit=340)
        demo = c.state(0)
        self.assertEqual(
            {n["id"]: n["done"] for n in demo["nodes"] if "agenda" in n}, counts
        )
        independent = [n for n in demo["nodes"] if n.get("initiative")]
        self.assertEqual(len(independent), 3)
        for n in independent:
            self.assertEqual(n["initiative"]["done"], 2)
            self.assertTrue(n["initiative"]["report"])
            self.assertIsNone(n["initiative"]["current"])
            self.assertTrue(
                any(
                    e["kind"] == "request"
                    and e["src"].startswith("pa_")
                    and e["dst"] == n["id"]
                    for e in demo["events"]
                )
            )
        routes = [
            (e["src"], e["dst"])
            for e in demo["events"]
            if e["kind"] == "request" and e["initiator"] in counts
        ]
        self.assertIn(("pa_lin", "pa_wu"), routes)
        self.assertIn(("pa_wu", "pa_lin"), routes)
        self.assertIn(("pa_lu", "directory_hotel"), routes)
        self.assertIn(("pa_lin", "directory_hotel"), routes)
        self.assertEqual(routes.count(("directory_hotel", "rooms")), 4)
        self.assertEqual(routes.count(("campaign_rules", "food_orders")), 6)
        self.assertTrue(
            any(e["kind"] == "decision" and e["src"] == "lin" for e in demo["events"])
        )
        self.assertTrue(
            any(e["kind"] == "decision" and e["src"] == "wu" for e in demo["events"])
        )
        c.control(dict(op="mode", mode="model"))
        self.assertEqual(c.w.backend, "model")
        self.assertEqual(c.state(0)["nodes"], initial)
        self.assertEqual(c.state(0)["messages"], 0)
        c.control(dict(op="mode", mode="fixture"))
        self.assertEqual(c.state(0)["messages"], demo["messages"])

    async def test_agendas_repeat_independently(self):
        c = self.controller
        await c.w.run(for_world(c.w), limit=680, continuous=True)
        for n in c.state(0)["nodes"]:
            self.assertFalse(n["failed"])
            if "agenda" in n:
                self.assertGreaterEqual(n["done"], 2 * len(n["agenda"]))
                tasks = c.w.db.execute(
                    "SELECT request FROM tasks WHERE owner=? AND finished=1 ORDER BY id",
                    (n["id"],),
                )
                self.assertEqual(
                    [r[0] for r in tasks][: 2 * len(n["agenda"])], n["agenda"] * 2
                )

    async def test_same_decision_separate_histories_and_rooms(self):
        c = self.controller
        agents = c.w.agents
        self.assertEqual(agents["lu"]["agenda"][:2], agents["zhou"]["agenda"][:2])
        self.assertEqual(agents["lu"]["agenda"][3], agents["zhou"]["agenda"][3])
        await c.w.run(for_world(c.w), limit=340)
        events = c.state(0)["events"]
        sessions = {}
        for name, price in [
            ("lin", "389"),
            ("wu", "419"),
            ("lu", "716"),
            ("zhou", "536"),
        ]:
            answers = [
                e["body"]
                for e in events
                if e["src"] == "pa_" + name
                and e["dst"] == name
                and e["kind"] == "dialogue"
            ]
            self.assertEqual(len(answers), 4)
            self.assertIn(price, answers[3 if name == "lin" else 2])
            if name in ("lu", "zhou"):
                sessions[name] = [
                    e["contextId"]
                    for e in events
                    if e["src"] == "pa_" + name
                    and e["dst"] == "campaign_rules"
                    and e["kind"] == "request"
                ]
                self.assertEqual(len(sessions[name]), 3)
                self.assertEqual(len(set(sessions[name])), 1)
                self.assertIn("Five Guys", answers[3])
                self.assertIn("试算", answers[3])
        self.assertNotEqual(sessions["lu"], sessions["zhou"])
        child_scopes = [
            e["contextId"]
            for e in events
            if e["src"] == "campaign_rules"
            and e["dst"] == "food_orders"
            and e["initiator"] in ("lu", "zhou")
        ]
        self.assertEqual(len(set(child_scopes)), 2)
        self.assertTrue(all(child_scopes.count(key) == 3 for key in set(child_scopes)))
