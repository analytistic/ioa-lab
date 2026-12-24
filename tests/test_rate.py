"""No provider calls. Check the actual admission boundary and dashboard controls."""

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import parse
from network import call_trace
from network.activity import Activity
from network.api import Controller
from network.drivers import for_world
from network.experiments import ExperimentError
from network.rate import DispatchStopped


class ActivityTests(unittest.TestCase):
    def test_slot_stays_put_until_its_own_message_finishes(self):
        activity = Activity()

        def start(msg, channel):
            activity.start(
                {"dst": "a", "channel": channel, "id": msg},
                {} if channel == "main" else {"original_request": {"src": channel}},
                "model",
            )

        start(1, "main")
        start(2, "b")
        start(3, "c")
        activity.phase(3, "tool", "python")
        activity.finish(2)
        start(4, "d")
        rows = activity.snapshot()["a"]
        self.assertEqual(
            [(r["slot"], r["msg"]) for r in rows], [(0, 1), (1, 4), (2, 3)]
        )
        self.assertEqual(rows[2]["tool"], "python")
        self.assertEqual(rows[2]["peer"], "c")


class RateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = {
            "harness": "pi",
            "agents": {
                "u": {
                    "kind": "user",
                    "identity": "user",
                    "agenda": [],
                    "user_checkins": False,
                },
                "pa": {"kind": "personal", "owner": "u", "identity": "assistant"},
            },
        }
        self.c = Controller(self.directory, cfg)
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])
        self.c.control(dict(op="create"))
        self.w = self.c.w
        self.rate = self.w.rate
        self.enterContext(patch.dict(os.environ, IOA_MODEL="stub", IOA_DOCKER="0"))
        self.enterContext(patch("shutil.which", return_value="node"))

    def change(self, value):
        self.c.control(dict(op="rpm", view=self.c.view_id, value=value))

    def seed(self, times):
        with self.w.db:
            self.w.db.executemany(
                """INSERT INTO model_calls(msg,actor,attempt,step,started,status)
                VALUES(?, 'pa',1,0,?,'error')""",
                enumerate(times, 100),
            )

    def test_validation_and_experiment_isolation(self):
        c = self.c
        self.assertEqual(c.state(-1)["rpm"]["limit"], 120)
        for bad in (False, None, -1, 0, 5, 11, 245, 30.0, "30"):
            with self.assertRaises(ExperimentError):
                self.change(bad)
        self.change(40)
        self.change(40)
        self.assertEqual(
            self.w.db.execute("SELECT count(*) FROM rpm_changes").fetchone()[0], 1
        )
        one = c.view_id
        c.control(dict(op="mode", mode="fixture"))
        self.assertIsNone(c.state(-1)["rpm"])
        with self.assertRaises(ExperimentError):
            self.change(20)
        c.control(dict(op="create"))
        self.assertEqual(c.state(-1)["rpm"]["limit"], 120)
        with self.assertRaises(ExperimentError):
            c.control(dict(op="rpm", view=one, value=50))
        c.control(dict(op="select", id=one))
        self.assertEqual(c.state(-1)["rpm"]["limit"], 40)

    def test_rolling_window_includes_failures_and_reductions(self):
        now = time.time()
        self.seed([now - 61, now - 60] + [now - 50 + i for i in range(12)])
        with patch("network.rate.time.time", return_value=now):
            self.assertEqual(self.rate.state()["actual"], 12)
            self.assertEqual(self.rate.delay(now), 0)
            self.change(10)
            self.assertAlmostEqual(self.rate.delay(now), 12)
            self.assertEqual(self.rate.delay(now + 12), 0)
            self.change(240)
            self.assertEqual(self.rate.delay(now), 0)

    async def test_live_increase_fifo_and_stop(self):
        self.change(10)
        calls = []

        async def dispatch(number):
            view = {"name": "pa", "event": {"id": number}}
            async with call_trace.record(self.w, view, 0, "pi", "stub", []):
                calls.append(number)

        await dispatch(1)
        queued = [asyncio.create_task(dispatch(i)) for i in range(2, 5)]
        await asyncio.sleep(0.03)
        self.assertEqual(self.rate.state()["by_actor"], {"pa": 3})
        self.change(240)
        await asyncio.wait_for(queued[0], 1.2)
        self.assertEqual(calls, [1, 2])
        self.rate.stop()
        results = await asyncio.wait_for(
            asyncio.gather(*queued[1:], return_exceptions=True), 0.6
        )
        self.assertTrue(all(isinstance(item, DispatchStopped) for item in results))
        self.assertEqual(self.rate.state()["waiting"], 0)
        self.assertEqual(self.rate.state()["actual"], 2)
        starts = [
            r[0]
            for r in self.w.db.execute("SELECT started FROM model_calls ORDER BY id")
        ]
        self.assertGreaterEqual(starts[1] - starts[0], 0.249)

    def node(self, name):
        return next(n for n in self.c.state(-1)["nodes"] if n["id"] == name)

    async def test_live_infer_tool_and_wait_are_distinct(self):
        self.w.add(dict(id="task", user="u", request="test"))
        self.change(240)
        generating = threading.Event()
        returned = threading.Event()
        executing = asyncio.Event()
        release = asyncio.Event()

        def generate(*args, capture):
            if not generating.is_set():
                capture["output"] = '{"to":"pa","text":"start"}'
                generating.set()
                if not returned.wait(4):
                    raise TimeoutError()
            else:
                capture["output"] = '{"to":"memory_search","text":"private query"}'
            return parse(capture["output"]), {}

        async def execute(*args):
            executing.set()
            await release.wait()
            return {"found": 42}

        with (
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=generate),
            patch("network.tools.execute", side_effect=execute),
        ):
            stop = asyncio.Event()
            task = asyncio.create_task(
                self.w.run(for_world(self.w), limit=2, stop=stop)
            )
            try:
                self.assertTrue(await asyncio.to_thread(generating.wait, 2))
                (user,) = self.node("u")["activity"]
                self.assertEqual((user["phase"], user["slot"]), ("infer", 0))
                returned.set()
                await asyncio.wait_for(executing.wait(), 2)
                (tool,) = self.node("pa")["activity"]
                self.assertEqual(
                    (tool["phase"], tool["tool"]), ("tool", "memory_search")
                )
                self.assertNotIn("private query", str(tool))
                self.assertFalse(self.node("u")["activity"])
                self.change(10)
                release.set()
                async with asyncio.timeout(1):
                    while not self.rate.waiting:
                        await asyncio.sleep(0.01)
                node = self.node("pa")
                (waiting,) = node["activity"]
                self.assertEqual(waiting["phase"], "rpm_wait")
                self.assertIsNone(waiting["tool"])
                self.assertEqual(waiting["msg"], tool["msg"])
                self.assertEqual(node["last_tool"]["tool"], "memory_search")
            finally:
                returned.set()
                release.set()
                stop.set()
                self.rate.stop()
                await asyncio.wait_for(task, 2)
            self.assertFalse(self.node("pa")["activity"])
            self.assertFalse(self.rate.waiting)

    async def test_stop_leaves_unsent_messages_pending(self):
        self.w.add(dict(id="task", user="u", request="test"))
        self.change(10)
        self.seed([time.time()])
        with (
            patch("pathlib.Path.exists", return_value=True),
            patch("network.api.configured", return_value=True),
            patch("harness.generate") as generate,
        ):
            self.c.control({"op": "start"})
            async with asyncio.timeout(1):
                while not self.rate.state()["waiting"]:
                    await asyncio.sleep(0.01)
            self.c.control({"op": "stop"})
            await asyncio.wait_for(self.c.task, 0.6)
            generate.assert_not_called()
        self.assertEqual(len(self.w.heads()), 1)
        self.assertEqual(self.w.tick, 0)
        self.assertEqual(self.rate.state()["waiting"], 0)
        self.assertEqual(
            self.w.db.execute("SELECT count(*) FROM failures").fetchone()[0], 0
        )

    async def test_stop_between_tools_and_resume_without_duplicate(self):
        self.w.add(dict(id="task", user="u", request="test"))
        self.change(240)
        responses = iter(
            [
                '{"to":"pa","text":"start"}',
                '{"to":"memory_search","text":"history"}',
                '{"to":"u","text":"ok"}',
            ]
        )

        def stub(adapter, model, messages, *, capture):
            capture.update(output=next(responses), usage={})
            return parse(capture["output"]), {}

        with (
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=stub),
            patch("network.tools.execute", return_value={"found": 42}) as execute,
        ):
            driver = for_world(self.w)
            await self.w.run(driver, limit=1)
            self.rate.start()
            stop = asyncio.Event()
            task = asyncio.create_task(self.w.run(driver, limit=1, stop=stop))
            async with asyncio.timeout(1.5):
                while not (execute.await_count and self.rate.waiting):
                    await asyncio.sleep(0.005)
            stop.set()
            self.rate.stop()
            await asyncio.wait_for(task, 0.6)
            self.assertEqual(self.rate.state()["actual"], 2)
            self.assertEqual(
                self.w.db.execute(
                    "SELECT status FROM model_calls ORDER BY id DESC LIMIT 1"
                ).fetchone()[0],
                "paused",
            )
            self.rate.start()
            await self.w.run(driver, limit=1)
            self.assertEqual(execute.await_count, 1)
            self.assertEqual(self.rate.state()["actual"], 3)
            payload = json.loads(
                self.w.db.execute(
                    "SELECT prompt FROM model_calls ORDER BY id DESC LIMIT 1"
                ).fetchone()[0]
            )
            self.assertIn('"found":42', payload[-1]["content"])
