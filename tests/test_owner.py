import json
import tempfile
import unittest
from pathlib import Path

from network.demo import fixture_driver
from network.workspace import volume
from network.world import World


class OwnerChannel(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.db"
        self.config = json.loads(Path("network/venue_example.json").read_text())
        for n in self.config["agents"].values():
            if n["kind"] == "user":
                n["agenda"] = []
                n["user_checkins"] = False
        self.config["agents"]["lin"]["agenda"] = ["帮我问沈梅几点吃饭"]
        self.driver = fixture_driver(self.config)

    async def test_invitation_across_restart(self):
        with World(self.path, self.config) as w:
            self.assertNotIn("mei", w.ips)
            self.assertFalse(w.shared("pa_mei"))
            self.assertFalse(w.shared("venue"))
            w.paused.add("mei")
            await w.run(self.driver, limit=4)
            self.assertEqual([m["kind"] for m in w.heads()], ["owner_query"])
            self.assertEqual(w.view(w.heads()[0])["targets"], ["pa_mei"])
            self.assertEqual(
                w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 0
            )
        with World(self.path) as w:
            await w.run(self.driver, limit=25)
            self.assertFalse(w.heads())
            self.assertEqual(
                w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 1
            )
            rows = [
                dict(x)
                for x in w.db.execute(
                    "SELECT * FROM inbox WHERE kind!='continue' ORDER BY id"
                )
            ]
            self.assertEqual(
                [r["kind"] for r in rows],
                [
                    "start",
                    "dialogue",
                    "request",
                    "owner_query",
                    "decision",
                    "reply",
                    "dialogue",
                ],
            )
            self.assertEqual(rows[-2]["reply"], rows[2]["id"])
            self.assertIn("dinner", rows[2]["body"])
            self.assertIn("吃饭", rows[3]["body"])
            self.assertIn("七点", rows[4]["body"])
            self.assertIn("7 pm", rows[5]["body"])
            self.assertIn("七点", rows[-1]["body"])
            self.assertEqual(rows[4]["channel"], w.ips["pa_lin"])
            self.assertEqual(rows[-1]["dst"], "lin")

    async def test_private_main_and_remote(self):
        self.config["agents"]["pa_mei"]["shared_memory"] = True
        self.config["agents"]["mei"]["agenda"] = ["主人的私人任务"]
        observed = []

        async def decide(v):
            if v["name"] == "pa_mei":
                observed.append(v)
            a, t = await self.driver(v)
            if v["name"] == "pa_mei":
                a["private_note"] = (
                    "私人约定" if v["session"]["ip"] is None else "邀请待定"
                )
                a["shared_note"] = "通用经验"
            return a, t

        with World(self.path, self.config) as w:
            await w.run(decide, limit=100)
            main = next(x for x in observed if x["session"]["ip"] is None)
            decision = next(x for x in observed if x["event"]["kind"] == "decision")
            self.assertNotIn("私人约定", str(decision))
            self.assertNotIn("主人的私人任务", str(decision))
            self.assertEqual(decision["files"], {})
            self.assertIn("邀请待定", decision["private_memory"])
            self.assertIn("通用经验", decision["shared_memory"])
            self.assertNotEqual(volume("demo", main), volume("demo", decision))
            self.assertEqual(
                w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 2
            )

    async def test_parallel_refusal_and_same_ip_order(self):
        self.config["agents"]["chen"]["agenda"] = ["另一项请求"]
        self.config["agents"]["pa_mei"]["shared_memory"] = False

        async def handle(v):
            e = v["event"]
            if e["kind"] == "owner_query":
                return dict(
                    to="pa_mei", text="不参加" if e["body"] == "lin" else "八点"
                ), {}
            if e["kind"] == "request":
                return dict(to="ask_owner", text=e["src"][3:]), {}
            if v["role"] == "personal" and e["kind"] == "dialogue":
                return dict(to="pa_mei", text="邀请"), {}
            if (
                v["role"] == "personal"
                and e["kind"] == "continue"
                and v["name"] == "pa_lin"
                and v["fixture_step"] == 1
            ):
                return dict(to="pa_mei", text="再次邀请"), {}
            if e["kind"] == "decision":
                self.assertIsNone(v["shared_memory"])
                return dict(to=v["targets"][0], text=e["body"]), {}
            if v["role"] == "personal":
                return dict(
                    to="wait"
                    if v["pending"]
                    else self.config["agents"][v["name"]]["owner"],
                    text="收到",
                ), {}
            return await self.driver(v)

        with World(self.path, self.config) as w:
            w.paused.add("mei")
            await w.run(handle, limit=9)
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM consultations WHERE closed IS NULL"
                ).fetchone()[0],
                2,
            )
            w.paused.clear()
            await w.run(handle, limit=60)
            replies = [
                tuple(r)
                for r in w.db.execute(
                    "SELECT dst,body FROM inbox WHERE kind='reply' ORDER BY dst,id"
                )
            ]
            self.assertEqual(
                replies,
                [("pa_chen", "八点"), ("pa_lin", "不参加"), ("pa_lin", "不参加")],
            )
            self.assertEqual(
                w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 2
            )
