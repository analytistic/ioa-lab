import json
import tempfile
import unittest
from pathlib import Path

from harness import parse
from network.workspace import volume
from network.world import World


class Contexts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "contexts.db"
        self.config = json.loads(Path("network/world.json").read_text())
        for a in self.config["agents"].values():
            if a["kind"] == "user":
                a.update(agenda=[], user_checkins=False)

    async def test_start_again_then_resume_original(self):
        visits = []
        replies = []

        async def drive(v):
            e = v["event"]
            if v["role"] == "user":
                return dict(
                    to="pa_mei" if e["kind"] == "start" else "done", text="查资料"
                ), {}
            if v["name"] == "venue":
                visits.append(v)
                return dict(to="pa_mei", text="已核实", private_note=e["body"]), {}
            if e["kind"] == "dialogue":
                action = dict(to="venue", text=e["task"])
                if e["task"] == "third":
                    returned = {
                        x["request"]: x["contextId"] for x in v["availableContexts"]
                    }
                    self.assertEqual(set(returned), {"first", "second"})
                    action["contextId"] = returned["first"]
                return parse(json.dumps(action)), {}
            if e["kind"] == "reply":
                replies.append(e)
            return dict(to="wait" if v["pending"] else "mei", text="处理"), {}

        for i, task in enumerate(("first", "second", "third")):
            with World(self.path, self.config if not i else None) as w:
                w.add(dict(id=task, user="mei", request="检查"))
                await w.run(drive, limit=15)
                for caller, destination, key in [
                    ("pa_lin", "venue", replies[0]["contextId"]),
                    ("pa_mei", "access", replies[0]["contextId"]),
                    ("pa_mei", "venue", "forged"),
                ]:
                    with self.assertRaises(ValueError):
                        w.send(
                            task,
                            caller,
                            destination,
                            "非法续聊",
                            "request",
                            context_id=key,
                        )
        self.assertEqual(len(visits), 3)
        self.assertEqual(len({x["taskId"] for x in replies}), 3)
        self.assertEqual(
            [v["session"]["contextId"] for v in visits],
            [e["contextId"] for e in replies],
        )
        self.assertNotEqual(replies[0]["contextId"], replies[1]["contextId"])
        self.assertEqual(replies[0]["contextId"], replies[2]["contextId"])
        self.assertEqual(visits[1]["history"], [])
        self.assertEqual(visits[1]["private_memory"], [])
        self.assertEqual(visits[2]["private_memory"], ["first"])
        self.assertEqual([r["body"] for r in visits[2]["history"]], ["first"])
        keys = [volume(self.path.as_posix(), v) for v in visits]
        self.assertNotEqual(keys[0], keys[1])
        self.assertEqual(keys[0], keys[2])

    async def test_nested_return_and_authority(self):
        downstream = []

        async def drive(v):
            e = v["event"]
            if v["role"] == "user":
                return dict(
                    to="pa_mei" if e["kind"] == "start" else "done", text="查询"
                ), {}
            if v["name"] == "pa_mei":
                if e["kind"] == "dialogue":
                    return dict(to="venue", text="问一下"), {}
                return dict(to="wait" if v["pending"] else "mei", text="完成"), {}
            if v["name"] == "access":
                downstream.append(v["session"]["contextId"])
                return dict(to="venue", text="收到"), {}
            if e["kind"] == "request":
                self.assertEqual(v["availableContexts"], [])
                if downstream:
                    with self.assertRaises(ValueError):
                        w.send(
                            e["task"],
                            "venue",
                            "access",
                            "跨会话",
                            "request",
                            e["id"],
                            context_id=downstream[0],
                        )
                return dict(to="access", text="查入场"), {}
            self.assertEqual(
                v["original_request"]["contextId"], v["session"]["contextId"]
            )
            self.assertNotEqual(e["contextId"], v["session"]["contextId"])
            if len(downstream) == 1:
                self.assertEqual(v["availableContexts"][0]["contextId"], e["contextId"])
                return dict(to="access", text="继续", contextId=e["contextId"]), {}
            return dict(to="pa_mei", text="结果"), {}

        with World(self.path, self.config) as w:
            for i in ("a", "b"):
                w.add(dict(id=i, user="mei", request="查询"))
                await w.run(drive, limit=20)
            self.assertEqual(len(downstream), 3)
            self.assertEqual(downstream[0], downstream[1])
            self.assertNotEqual(downstream[1], downstream[2])
