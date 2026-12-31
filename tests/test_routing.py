import json
import tempfile
import unittest
from pathlib import Path

from network.drivers import prompt
from network.routing import context_id, creates_cycle
from network.workspace import volume
from network.world import World


class Routing(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "lab.db"
        self.c = json.loads(Path("network/venue_example.json").read_text())
        self.c.update(json.loads(Path("network/example-lans.json").read_text()))
        for a in self.c["agents"].values():
            if a["kind"] == "user":
                a.update(agenda=[], user_checkins=False)
        self.c["agents"]["chen"]["agenda"] = ["A"]

    def test_context_direction(self):
        self.assertNotEqual(context_id("a", "b"), context_id("b", "a"))
        self.assertNotEqual(context_id("a", "main"), context_id("a"))
        self.assertNotEqual(context_id("a/from/b", "c"), context_id("a", "b/from/c"))

    def test_history_privacy_after_tools(self):
        event = dict(kind="request", task="other-user-000001", body="检查")
        v = dict(
            role="public",
            identity="场馆",
            original_request={"taskId": "req-1"},
            event=event,
            history=[event],
            shared_memory=None,
        )
        for trace in (None, [{"result": "ok"}]):
            payload = prompt(v, trace)[1]["content"]
            self.assertNotIn("other-user-000001", payload)
            self.assertIn("req-1", payload)
        self.assertIn("task", event)
        query = dict(event, kind="owner_query")
        local = dict(
            role="user",
            identity="主人",
            history=[query],
            event=dict(kind="dialogue", task="my-task"),
        )
        payload = prompt(local)[1]["content"]
        self.assertNotIn("other-user-000001", payload)
        self.assertIn("my-task", payload)

    async def test_shared_exit_and_private_sessions(self):
        self.c["context_policy"] = "peer"
        self.c["agents"]["zhou"]["agenda"] = ["B"]
        seen = {}

        async def drive(v):
            e = v["event"]
            if v["role"] == "user":
                return dict(
                    to="done" if e["kind"] == "dialogue" else v["targets"][0],
                    text=e["body"],
                ), {}
            if v["role"] == "personal":
                if e["kind"] == "dialogue":
                    return dict(to="access", text=e["body"]), {}
                return dict(
                    to="wait" if v["pending"] else self.c["agents"][v["name"]]["owner"],
                    text="完成",
                ), {}
            self.assertEqual(e["src_ip"], "192.0.2.10")
            self.assertEqual(v["session"]["ip"], e["src_ip"])
            self.assertNotIn("pa_chen", v["contacts"])
            self.assertNotIn("pa_zhou", v["contacts"])
            self.assertIn("venue", v["contacts"])
            self.assertIn(e["src"], v["targets"])
            self.assertEqual(v["history"], [])
            seen[e["src"]] = volume("case", v)
            return dict(to=e["src"], text=e["body"], private_note=e["body"]), {}

        with World(self.path, self.c) as w:
            with self.assertRaises(ValueError):
                w.send("t", "access", "pa_chen", "test", "request")
            with self.assertRaises(ValueError):
                w.send("t", "access", "pa_chen", "test", "reply", 999)
            self.assertIn("pa_zhou", w.directory.contacts("pa_chen"))
            await w.run(drive, workers=1, limit=40)
            self.assertEqual(len(set(seen.values())), 2)
            for agent, note in zip(("pa_chen", "pa_zhou"), ("A", "B")):
                self.assertEqual(
                    w.context("access", w.ips[agent])["private_memory"], [note]
                )
            self.assertEqual(
                w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 2
            )

    async def test_restart_nested_then_owner(self):
        # A private caller -> public -> personal -> public -> owner decision
        observations = []

        async def drive(v):
            e = v["event"]
            name = v["name"]

            def send(dst, text="请核对"):
                return dict(to=dst, text=text), {}

            if name == "chen":
                return send("done" if e["kind"] == "dialogue" else "pa_chen")
            if name == "pa_chen":
                if e["kind"] == "dialogue":
                    return send("access")
                if v["pending"]:
                    return send("wait")
                return send("chen")
            if name == "access":
                if e["kind"] == "request":
                    return send("pa_mei")
                self.assertEqual(v["original_request"]["src"], "pa_chen")
                return send("pa_chen", e["body"])
            if name == "pa_mei":
                observations.append(
                    (
                        volume("test", v),
                        v["original_request"]["taskId"],
                        v["session"]["contextId"],
                    )
                )
                if e["kind"] == "reply":
                    self.assertNotEqual(e["taskId"], v["original_request"]["taskId"])
                    self.assertNotEqual(e["contextId"], v["session"]["contextId"])
                if e["kind"] == "request":
                    return send("supply")
                if e["kind"] == "reply":
                    return send("ask_owner")
                return send("access", e["body"])
            if name == "mei":
                return send("pa_mei", "同意")
            self.assertEqual(name, "supply")
            self.assertNotIn("access", v["targets"])
            self.assertNotIn("pa_chen", v["targets"])
            return send("pa_mei", "有货")

        with World(self.path, self.c) as w:
            await w.run(drive, limit=5, workers=1)
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM delegates").fetchone()[0], 2
            )
            lanes = {
                m["dst"]: w.lane(m)
                for m in w.db.execute("SELECT * FROM inbox WHERE kind='request'")
            }
            self.assertTrue(creates_cycle(w.db, lanes["supply"], lanes["access"]))
            other = ("access", w.ips["pa_chen"], "different-context")
            self.assertFalse(creates_cycle(w.db, lanes["supply"], other))
        with World(self.path) as w:
            await w.run(drive, limit=24)
            self.assertEqual(len(observations), 3)
            self.assertEqual(len(set(observations)), 1)
            self.assertEqual(
                w.db.execute("SELECT finished FROM tasks").fetchone()[0], 1
            )
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM delegates WHERE closed IS NULL"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                w.db.execute(
                    "SELECT body FROM inbox WHERE kind='reply' AND dst='pa_chen'"
                ).fetchone()[0],
                "同意",
            )
