import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from network.api import Controller
from network.drivers import for_world
from network.experiments import ExperimentError
from network.rate import DispatchStopped, ModelRate
from transport import RateLimited, retry_seconds


class Inspection(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, IOA_MODEL="hy4", IOA_DOCKER="0"))
        self.c = Controller(root, json.loads(Path("network/console.json").read_text()))
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])

    async def read(self, kind, **params):
        return await self.c.inspect(dict(view=self.c.view_id, kind=kind, **params))

    async def test_cross_agent_and_paging(self):
        c = self.c
        await c.w.run(for_world(c.w), limit=270)
        history = await self.read("tasks", owner="lin")
        self.assertTrue(history["items"])
        self.assertEqual({"lin"}, {t["owner"] for t in history["items"]})
        t = next(t for t in history["items"] if t["id"] == "lin-000002")
        trace = await self.read("events", task=t["id"])
        self.assertEqual(trace["task"]["request"], t["request"])
        self.assertIn("done", [r["kind"] for r in trace["items"]])
        msgs = [r for r in trace["items"] if r["kind"] == "message"]
        self.assertTrue(any(m["name"] == "request" for m in msgs))
        for m in msgs:
            one = await self.read("event", id=m["id"])
            self.assertTrue(one["text"])
            self.assertNotIn("inputs", one)
        first = await self.read("events")
        second = await self.read("events", cursor=first["items"][-1]["cursor"])
        self.assertTrue(first["more"] and second["items"])
        self.assertLess(second["items"][0]["id"], first["items"][-1]["id"])
        self.assertEqual(
            (await self.read("report"))["messages"], c.state(-1)["messages"]
        )
        c.control({"op": "create"})
        with self.assertRaises(ExperimentError):
            await c.inspect(dict(view="fixture", kind="tasks"))
        self.assertFalse((await self.read("events"))["items"])

    async def test_node_model_scope_and_persistence(self):
        c = self.c
        c.control({"op": "create"})
        op = dict(op="node_model", view=c.view_id, node="pa_lin", value="hy4-flash")
        c.control(op)
        self.assertEqual(c.models()["pa_lin"], "hy4-flash")
        self.assertEqual(c.models()["lin"], "hy4")
        with self.assertRaises(ExperimentError):
            c.control(dict(op, value="bad model"))
        c.control({"op": "create"})
        self.assertEqual(c.models()["pa_lin"], "hy4")
        with self.assertRaises(ExperimentError):
            c.control(op)
        c.select(op["view"])
        self.assertEqual(c.models()["pa_lin"], "hy4-flash")
        self.assertEqual(
            (await self.read("report"))["model_changes"][0]["actor"], "pa_lin"
        )

    async def test_tool_observations_and_report(self):
        c = self.c
        c.control({"op": "create"})
        w = c.w
        w.paused.update(n for n in w.agents if n not in ("lin", "pa_lin"))
        w.rate.set_limit(240)
        actions = iter(
            [
                dict(to="pa_lin", text="hello"),
                dict(to="memory_search", text="test", private_note="not published"),
                dict(to="lin", text="hello"),
            ]
        )

        def generate(*args, capture):
            a = next(actions)
            capture.update(output=json.dumps(a), usage=dict(total_tokens=18))
            return a, capture["usage"]

        with (
            patch("harness.generate", side_effect=generate),
            patch("network.tools.execute", return_value={"ok": True}),
        ):
            await w.run(for_world(w), limit=2)
        data = await self.read("events", actor="pa_lin", phase="tool")
        self.assertEqual(len(data["items"]), 1)
        one = await self.read("event", id=data["items"][0]["id"])
        self.assertEqual(one["result"], {"ok": True})
        self.assertEqual(one["input"], "test")
        self.assertNotIn("not published", str(one))
        r = await self.read("report")
        self.assertEqual((r["calls"], r["tokens"]), (3, 54))
        self.assertEqual(r["phases"]["infer"]["count"], 3)
        self.assertEqual(r["tools"]["memory_search"]["count"], 1)
        self.assertEqual(r["phases"]["rpm_wait"]["count"], 3)

    async def test_hot_switch_after_admission(self):
        c = self.c
        c.control({"op": "create"})
        w = c.w
        w.paused.update(n for n in w.agents if n not in ("lin", "pa_lin"))
        w.rate.set_limit(240)
        calls = []
        import threading

        started = threading.Event()
        release = threading.Event()

        def stub(adapter, model, messages, *, capture):
            calls.append(model)
            if len(calls) == 1:
                a = dict(to="pa_lin", text="hello")
            elif len(calls) == 2:
                started.set()
                if not release.wait(5):
                    raise TimeoutError()
                a = dict(to="memory_search", text="test")
            else:
                a = dict(to="lin", text="hello")
            capture.update(output=json.dumps(a), usage={})
            return a, {}

        async def switch(model):
            await c.request(
                dict(op="node_model", view=c.view_id, node="pa_lin", value=model), 0
            )

        with patch("harness.generate", side_effect=stub):
            driver = for_world(w)
            await w.run(driver, limit=1)
            w.rate.defer(time.time() + 0.5)
            task = asyncio.create_task(w.run(driver, limit=1))
            try:
                async with asyncio.timeout(3):
                    while not w.rate.waiting["pa_lin"]:
                        await asyncio.sleep(0.005)
                await switch("B")
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                await switch("C")
                self.assertEqual(w.activity.snapshot()["pa_lin"][0]["model"], "B")
            finally:
                release.set()
                await asyncio.wait_for(task, 5)
        self.assertEqual(calls, ["hy4", "B", "C"])
        self.assertEqual(
            [r[0] for r in w.db.execute("SELECT model FROM model_calls ORDER BY id")],
            calls,
        )
        self.assertEqual(
            (await self.read("report"))["mixed_tasks"][0]["actor"], "pa_lin"
        )

    async def test_cooldown_on_other_nodes_restart_stop(self):
        c = self.c
        c.control({"op": "create"})
        w = c.w
        from network.call_trace import record

        with self.assertRaises(RateLimited):
            async with record(
                w, {"name": "lin", "event": {"id": 12}}, 0, "pi", "stub", []
            ):
                raise RateLimited(retry_after=17)
        rate = ModelRate(w.db)
        self.assertGreater(rate.delay(time.time()), 15)

        async def wait():
            async with rate.admit("wu"):
                self.fail("sent in cooldown")

        pending = asyncio.create_task(wait())
        await asyncio.sleep(0.02)
        rate.set_limit(240)
        self.assertTrue(rate.waiting["wu"])
        rate.stop()
        with self.assertRaises(DispatchStopped):
            await pending

    async def test_stop_writes_report_and_tracks_hot_switch(self):
        c = self.c
        c.control({"op": "create"})
        c.w.paused.update(c.w.agents)
        with (
            patch("network.api.configured", return_value=True),
            patch("network.api.for_world", return_value=None),
        ):
            c.control({"op": "start"})
            await c.request(
                dict(op="node_model", node="lin", view=c.view_id, value="b"), -1
            )
            c.control({"op": "stop"})
            await asyncio.wait_for(c.task, 2)
        self.assertFalse(c.error)
        report = json.loads(
            c.w.db.execute("SELECT data FROM final_report").fetchone()[0]
        )
        self.assertFalse(report["active"])
        self.assertEqual(report["node_models"]["lin"], "b")
        self.assertEqual(report["calls"], 0)

    def test_retry_header(self):
        self.assertEqual(retry_seconds("7"), 7)
        with patch("transport.time.time", return_value=0):
            self.assertEqual(retry_seconds("Thu, 01 Jan 1970 00:00:11 GMT"), 11)
        self.assertIsNone(retry_seconds("unknown"))
