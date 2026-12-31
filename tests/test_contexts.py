import asyncio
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

    async def test_one_ip_six_contexts_share_five_slots(self):
        entered = asyncio.Queue()
        gates = [asyncio.Event() for _ in range(6)]

        async def drive(v):
            self.assertEqual(v["name"], "venue")
            entered.put_nowait(v)
            await gates[int(v["event"]["body"])].wait()
            return dict(to="pa_mei", text="已收到"), {}

        with World(self.path, self.config) as w:
            with w.db:
                w.db.execute(
                    "INSERT INTO tasks(id,owner,request) VALUES('a','mei','查询')"
                )
                for n in range(6):
                    w.send("a", "pa_mei", "venue", str(n), "request")
            w.paused.add("pa_mei")
            runner = asyncio.create_task(w.run(drive, limit=6))
            try:
                async with asyncio.timeout(4):
                    first = [await entered.get() for _ in range(5)]
                    self.assertEqual(
                        {v["session"]["ip"] for v in first}, {w.ips["pa_mei"]}
                    )
                    self.assertEqual(len({v["session"]["contextId"] for v in first}), 5)
                    self.assertEqual(len(w.active), 5)
                    self.assertTrue(entered.empty())
                    gates[2].set()
                    self.assertEqual((await entered.get())["event"]["body"], "5")
                    self.assertEqual(len(w.active), 5)
            finally:
                for gate in gates:
                    gate.set()
                await asyncio.wait_for(runner, 4)

    async def test_pending_delegations_resume_by_context_across_upgrade(self):
        def heads(dst):
            return [m for m in w.heads() if m["dst"] == dst]

        async def step(m, dst):
            with w.db:
                await w.commit(m, w.view(m), (dict(to=dst, text=m["body"]), {}))

        def send(body, ctx=None):
            return w.send("a", "pa_mei", "venue", body, "request", context_id=ctx)

        with World(self.path, self.config) as w:
            with w.db:
                w.db.execute(
                    "INSERT INTO tasks(id,owner,request) VALUES('a','mei','查询')"
                )
                send("start")
            (initial,) = heads("venue")
            ctx = initial["thread"]
            await step(initial, "pa_mei")
            # A processed reply grants the caller access to this context.
            await step(heads("pa_mei")[0], "mei")
            with w.db:
                first = send("one", ctx)
                later = send("follow-up", ctx)
                second = send("two")
                w.db.execute("INSERT INTO failures VALUES(?,1,1e12,'error')", (first,))
                self.assertEqual([m["id"] for m in heads("venue")], [second])
                w.db.execute("DELETE FROM failures WHERE msg=?", (first,))
            self.assertEqual([m["id"] for m in heads("venue")], [first, second])
            await step(heads("venue")[0], "access")
            # Simulate the previous on-disk schema with a suspended parent.
            w.db.executescript("""
                DROP INDEX delegating_lane;
                ALTER TABLE delegates DROP COLUMN queue_context;
                CREATE UNIQUE INDEX delegating ON delegates(agent,peer) WHERE closed IS NULL;
            """)

        with World(self.path) as w:
            (other,) = heads("venue")
            self.assertEqual(other["id"], second)
            await step(other, "access")
            self.assertFalse(heads("venue"))
            self.assertEqual(len(heads("access")), 2)

        with World(self.path) as w:
            one, two = heads("access")
            for child, parent in [(two, other), (one, initial)]:
                await step(child, "venue")
                (reply,) = heads("venue")
                self.assertEqual(reply["thread"], parent["thread"])
                self.assertEqual(reply["channel"], w.ips["pa_mei"])
                self.assertEqual(
                    w.view(reply)["original_request"]["body"], child["body"]
                )
                await step(reply, "pa_mei")
            self.assertEqual([m["id"] for m in heads("venue")], [later])
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM delegates WHERE closed IS NULL"
                ).fetchone()[0],
                0,
            )
