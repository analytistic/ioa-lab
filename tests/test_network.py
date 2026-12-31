import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from network.demo import fixture_driver
from network.world import World, dumps


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.db"
        self.c = json.loads(
            Path(__file__)
            .resolve()
            .parents[1]
            .joinpath("network")
            .joinpath("world.json")
            .read_text()
        )
        for a in self.c["agents"].values():
            if a["kind"] == "user":
                a.update(pause=0, agenda=a["agenda"][:1])
        self.driver = fixture_driver(self.c)

    async def test_no_head_of_line_blocking(self):
        blocked = asyncio.Event()
        active = set()
        public_requests = []

        async def drive(v):
            name = v["name"]
            lane = (name, v["session"]["ip"])
            self.assertNotIn(lane, active)
            active.add(lane)
            if name == "venue":
                public_requests.append(v["event"]["id"])
                await asyncio.wait_for(blocked.wait(), 2)
            if name == "access":
                blocked.set()
            r = await self.driver(v)
            active.remove(lane)
            return r

        with World(self.path, self.c) as w:
            await w.run(drive, limit=100)
            self.assertTrue(blocked.is_set())
            self.assertEqual(len(public_requests), 4)
            self.assertEqual(public_requests, sorted(public_requests))
            self.assertEqual(
                w.db.execute("select sum(finished) from tasks").fetchone()[0], 2
            )
            for r in w.db.execute("select * from inbox where kind='request'"):
                reply = w.db.execute(
                    "select * from inbox where reply=? and kind='reply'", (r["id"],)
                ).fetchall()
                self.assertEqual(
                    [(x["src"], x["dst"], x["task"]) for x in reply],
                    [(r["dst"], r["src"], r["task"])],
                )
            self.assertEqual(
                w.db.execute(
                    "select count(*) from inbox where src='clock' and body like '08:45%'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                w.db.execute(
                    "select count(*) from memories where scope='main'"
                ).fetchone()[0],
                2,
            )

    async def test_a2a_queue_and_working_requests_survive_a_long_wait(self):
        from a2a.types.a2a_pb2 import TaskState

        from network.protocol import mark_working

        # Two assistants contact the same service. Leave one message queued
        # and simulate a dispatch interrupted before its first model response.
        with World(self.path, self.c) as w:
            await w.run(self.driver, limit=4, workers=1)
            requests = w.db.execute(
                "SELECT * FROM inbox WHERE kind='request' ORDER BY id"
            ).fetchall()
            self.assertEqual(len(requests), 2)
            with w.db:
                mark_working(w.db, requests[0])

        with (
            patch("time.time", return_value=time.time() + 86400),
            World(self.path) as w,
        ):
            pending = [
                w.view(m)["pending"] for m in w.heads() if m["kind"] == "continue"
            ]
            self.assertEqual(pending, [[r["dst"]] for r in requests])
            await w.run(self.driver, limit=100)
            for request in requests:
                replies = w.db.execute(
                    """SELECT q.sdk_state, r.dst, r.created-q.created, r.processed
                       FROM inbox q JOIN inbox r ON r.reply=q.id AND r.kind='reply'
                       WHERE q.id=?""",
                    (request["id"],),
                ).fetchall()
                self.assertEqual(len(replies), 1)
                state, target, elapsed, processed = replies[0]
                self.assertEqual(state, TaskState.TASK_STATE_COMPLETED)
                self.assertEqual(target, request["src"])
                self.assertGreaterEqual(elapsed, 86400)
                self.assertIsNotNone(processed)
            self.assertFalse(w.db.execute("SELECT 1 FROM failures").fetchone())

    async def test_legacy_notes_import_once(self):
        with World(self.path, self.c) as w:
            with w.db:
                w.db.execute(
                    "CREATE TABLE notes(actor TEXT,scope TEXT,body TEXT,seq INTEGER)"
                )
                w.db.execute("INSERT INTO notes VALUES('pa_mei','mei','工具笔记',1)")
                w.db.execute(
                    "INSERT INTO memories VALUES('pa_mei','main',1,'附带笔记')"
                )
        for _ in range(2):
            with World(self.path) as w:
                self.assertEqual(
                    w.context("pa_mei", "main")["private_memory"],
                    ["工具笔记\n附带笔记"],
                )
                self.assertEqual(
                    w.context("pa_mei", w.ips["pa_lin"])["private_memory"], []
                )

    async def test_visibility(self):
        for mode in ["private", "shared"]:
            with World(self.path.with_suffix("." + mode), self.c, visibility=mode) as w:
                await w.run(self.driver, limit=100)
                for who in ["venue", "access", "pa_mei", "pa_lin", "mei", "lin"]:
                    for r in w.db.execute("select * from turns where actor=?", (who,)):
                        view = json.loads(r["inputs"])
                        for ref in view["history"]:
                            actor, owner = w.db.execute(
                                "select actor,owner from turns where seq=?", (ref,)
                            ).fetchone()
                            self.assertEqual(actor, who)
                            self.assertEqual(owner, r["owner"])
                owners = {e["task"].split("-")[0] for e in w.history("venue", "mei")}
                self.assertEqual(owners, {"mei"})
                self.assertNotIn("讲座彩排预计", dumps(w.history("pa_lin", "mei")))
                self.assertNotIn("展览负责人，希望", dumps(w.history("venue", "mei")))

    async def test_resume_and_fork(self):
        branch = self.path.with_suffix(".fork")
        with World(self.path, self.c) as w:
            await w.run(self.driver, limit=8)
            with self.assertRaises(RuntimeError):
                World(self.path)
            w.snapshot(branch)
        for p in [self.path, branch]:
            with World(p) as w:
                await w.run(self.driver, limit=100)
                self.assertEqual(w.heads(), [])
                self.assertEqual(
                    w.db.execute("select sum(finished) from tasks").fetchone()[0], 2
                )
                self.assertEqual(
                    w.db.execute(
                        "select count(*) from inbox where processed is null"
                    ).fetchone()[0],
                    0,
                )

    async def test_cycles_and_stop(self):
        stop = asyncio.Event()
        with World(self.path, self.c) as w:

            async def drive(v):
                if v["event"]["kind"] == "start" and v["history"]:
                    stop.set()
                return await self.driver(v)

            await w.run(drive, limit=90, continuous=True, stop=stop)
            self.assertTrue(stop.is_set())
            self.assertGreater(
                w.db.execute("select count(*) from tasks").fetchone()[0], 2
            )

    async def test_unauthorized_and_retry(self):
        async def bad(v):
            return {"to": "access", "text": "bad"}, {}

        with World(self.path, self.c) as w:
            await w.run(bad, limit=2, continuous=True)
            self.assertEqual(
                w.db.execute("select count(*) from turns").fetchone()[0], 0
            )
            self.assertEqual(
                w.db.execute("select count(*) from failures").fetchone()[0], 2
            )
            self.assertEqual(
                w.db.execute("select count(*) from inbox").fetchone()[0], 2
            )
            with w.db:
                w.db.execute("update failures set retry=0")
            await w.run(self.driver, limit=100)
            self.assertEqual(
                w.db.execute("select count(*) from failures").fetchone()[0], 0
            )

    async def test_sessions(self):
        self.c["context_policy"] = "peer"
        self.c["session_chars"] = 1
        self.c["agents"]["venue"]["max_parallel_ips"] = 1
        for visibility in ("shared", "private"):
            path = self.path.with_suffix("." + visibility)
            with World(path, self.c, visibility=visibility) as w:
                await w.run(self.driver, limit=100)
            with World(path) as w:
                self.assertEqual(len(set(w.ips.values())), 4)
                self.assertEqual(
                    w.db.execute(
                        "SELECT count(*) FROM sessions WHERE actor IN ('venue','access')"
                    ).fetchone()[0],
                    4,
                )
                self.assertEqual(
                    w.db.execute(
                        "SELECT count(*) FROM memories WHERE scope='*'"
                    ).fetchone()[0],
                    6 if visibility == "shared" else 0,
                )
                views = [
                    json.loads(r[0])
                    for r in w.db.execute(
                        "SELECT inputs FROM turns WHERE actor='venue' ORDER BY seq"
                    )
                ]
                for i, v in enumerate(views):
                    ip = v["event"]["src_ip"]
                    self.assertEqual(ip, w.ips[v["event"]["src"]])
                    self.assertEqual(v["session"]["ip"], ip)
                    self.assertEqual(v["history"], [])
                    seen = any(prev["event"]["src_ip"] == ip for prev in views[:i])
                    self.assertEqual(bool(v["session"]["summary"]), seen)
                    self.assertEqual(
                        v["private_memory"], ["Source IP: " + ip] if seen else []
                    )
                    self.assertEqual(
                        v["shared_memory"],
                        ["Public schedule for venue"] * i
                        if visibility == "shared"
                        else None,
                    )
                self.assertFalse(
                    w.db.execute(
                        "SELECT 1 FROM inbox WHERE body LIKE '%Source IP: 10.%'"
                    ).fetchone()
                )
                w.add(dict(id="next", user="mei", request="后续安排"))
                await w.run(self.driver, limit=60)
                v = json.loads(
                    w.db.execute(
                        "SELECT inputs FROM turns WHERE task='next' AND actor='venue' ORDER BY seq LIMIT 1"
                    ).fetchone()[0]
                )
                self.assertEqual(
                    v["private_memory"], ["Source IP: " + w.ips["pa_mei"]] * 2
                )
                self.assertTrue(v["session"]["summary"])

    def test_duplicate_ip(self):
        self.c["agents"]["pa_lin"]["ip"] = self.c["agents"]["pa_mei"]["ip"]
        with self.assertRaises(ValueError):
            World(self.path, self.c)

    async def test_five_ips_refill_and_session_order(self):
        self.c["context_policy"] = "peer"
        agents = self.c["agents"]
        for i in range(7):
            agents[f"u{i}"] = dict(kind="user", owner=f"u{i}", identity="用户")
            agents[f"p{i}"] = dict(kind="personal", owner=f"u{i}", identity="助手")
        entered = asyncio.Queue()
        gates = [asyncio.Event() for _ in range(8)]
        pending = set()
        calls = []

        async def driver(v):
            if v["role"] == "user":
                return dict(to="done", text="完成"), {}
            if v["role"] == "personal":
                return dict(
                    to="wait" if v["pending"] else agents[v["name"]]["owner"],
                    text="收到",
                ), {}
            src = v["event"]["src"]
            self.assertNotIn(src, pending)
            pending.add(src)
            idx = len(calls)
            calls.append(v)
            entered.put_nowait(src)
            await gates[idx].wait()
            pending.remove(src)
            return dict(
                to=src, text="收到", private_note=src, shared_note=f"公开{idx}"
            ), {}

        with World(self.path, self.c, visibility="shared") as w:
            with w.db:
                # Queue two messages from p0 before any other IP.
                for i in range(7):
                    task = f"job{i}"
                    w.db.execute(
                        "INSERT INTO tasks(id,owner,request) VALUES(?,?,?)",
                        (task, f"u{i}", "测试"),
                    )
                    w.send(task, f"p{i}", "venue", "第一条", "request")
                    if i == 0:
                        w.send(task, "p0", "venue", "第二条", "request")
            # Do not release the default users' agendas in this queue test.
            for u in ("mei", "lin"):
                w.agents[u]["agenda"] = []
            stop = asyncio.Event()
            runner = asyncio.create_task(
                w.run(driver, workers=12, continuous=True, stop=stop)
            )

            async def take():
                return await asyncio.wait_for(entered.get(), 2)

            try:
                self.assertEqual(
                    [await take() for _ in range(5)], [f"p{i}" for i in range(5)]
                )
                self.assertEqual(len(calls), 5)
                self.assertTrue(all(v["shared_memory"] == [] for v in calls))
                gates[2].set()
                self.assertEqual(await take(), "p5")
                self.assertEqual(calls[5]["shared_memory"], ["公开2"])
                self.assertEqual(calls[5]["private_memory"], [])
                gates[0].set()
                self.assertEqual(await take(), "p0")
                self.assertEqual(calls[6]["private_memory"], ["p0"])
                self.assertEqual([x["body"] for x in calls[6]["history"]], ["第一条"])
                gates[1].set()
                self.assertEqual(await take(), "p6")
                self.assertEqual(len(pending), 5)
            finally:
                stop.set()
                for gate in gates:
                    gate.set()
                await asyncio.wait_for(runner, 2)
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM memories WHERE scope='*'"
                ).fetchone()[0],
                8,
            )

    def test_peer_policy_retry_blocks_only_one_ip(self):
        self.c["context_policy"] = "peer"
        with World(self.path, self.c) as w:
            with w.db:
                w.release(False)
                first = w.send("mei-000001", "pa_mei", "venue", "a", "request")
                w.send("mei-000001", "pa_mei", "venue", "b", "request")
                other = w.send("lin-000001", "pa_lin", "venue", "c", "request")
                w.db.execute("INSERT INTO failures VALUES(?,1,1e12,'error')", (first,))
            self.assertEqual(
                [m["id"] for m in w.heads() if m["dst"] == "venue"], [other]
            )
