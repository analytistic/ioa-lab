import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from network.api import Controller


class ControlTest(unittest.IsolatedAsyncioTestCase):
    async def test_delegated_reply_visible(self):
        from network.demo import fixture_driver

        with tempfile.TemporaryDirectory() as folder:
            config = json.loads(Path("network/venue_example.json").read_text())
            for n, a in config["agents"].items():
                if a["kind"] == "user":
                    a["agenda"] = a["agenda"][:1] if n == "chen" else []
            c = Controller(folder, config)
            with c.w as w:
                await w.run(fixture_driver(config), limit=80)
                state = c.state(0)
                self.assertEqual(len(state["events"]), state["messages"])
                q = next(
                    e
                    for e in state["events"]
                    if e["src"] == "venue" and e["dst"] == "access"
                )
                self.assertEqual(q["src_ip"], w.ips["venue"])
                self.assertTrue(
                    all(
                        not n["lan"]
                        and n["shared_memory"] == (n["service_mode"] == "individual")
                        for n in state["nodes"]
                    )
                )
                self.assertTrue(
                    any(
                        e["kind"] == "reply"
                        and e["reply"] == q["id"]
                        and e["dst"] == "venue"
                        and e["taskId"] == q["taskId"]
                        and e["contextId"] == q["contextId"]
                        for e in state["events"]
                    )
                )

    async def test_controls(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(folder, json.loads(Path("network/venue_example.json").read_text()))
            self.addCleanup(lambda: [w.close() for w in c.worlds.values()])
            c.control(dict(op="pause", node="mei", value=True))
            c.control(dict(op="pause", node="venue", value=True))
            c.control(dict(op="capacity", node="venue", value=2))
            with self.assertRaises(ValueError):
                c.control(dict(op="capacity", node="venue", value=0))
            c.control(dict(op="start"))
            try:
                with self.assertRaises(ValueError):
                    c.control(dict(op="mode", mode="model"))
                async with asyncio.timeout(7):
                    while True:
                        state = c.state(-1)
                        nodes = {n["id"]: n for n in state["nodes"]}
                        if nodes["venue"]["queue"] >= 3:
                            break
                        await asyncio.sleep(0.1)
                self.assertEqual(nodes["venue"]["active"], 0)
                self.assertIsNone(nodes["mei"]["current"])
                self.assertTrue(state["events"])
                c.control(dict(op="pause", node="venue", value=False))
                async with asyncio.timeout(3):
                    while (
                        next(n for n in c.state(-1)["nodes"] if n["id"] == "venue")[
                            "active"
                        ]
                        != 2
                    ):
                        await asyncio.sleep(0.05)
            finally:
                c.control(dict(op="stop"))
                await c.task
            self.assertEqual(c.state(-1)["status"], "idle")
            c.control(dict(op="mode", mode="model"))
            self.assertEqual(c.state(-1)["messages"], 0)
            c.control(dict(op="mode", mode="fixture"))
            self.assertGreater(c.state(-1)["messages"], 0)
