"""Model providers may signal throttling. Neither a malformed action nor a web tool is one."""

import asyncio
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from harness import ROOT
from network.api import Controller
from network.drivers import for_world


class ErrorStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        # A 500 mentioning "429" in the body must not count.
        self.send_response(self.server.code)
        self.send_header("Retry-After", "3")
        self.end_headers()
        self.wfile.write(b"429 rate limit")


class RateMonitor(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = {
            "harness": "pi",
            "agents": {
                "u": {"kind": "user", "identity": "user", "agenda": []},
                "pa": {"kind": "personal", "identity": "assistant", "owner": "u"},
            },
        }
        self.c = Controller(root, cfg)
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])
        self.c.control(dict(op="create"))
        self.w = self.c.w

    async def exercise(self, adapter):
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), ErrorStub))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addAsyncCleanup(asyncio.to_thread, server.shutdown)
        self.enterContext(
            patch.dict(
                os.environ,
                IOA_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
                IOA_MODEL="stub",
                IOA_API_KEY="local-test",
                IOA_DOCKER="0",
                NO_PROXY="127.0.0.1",
                no_proxy="127.0.0.1",
            )
        )
        self.w.config["harness"] = adapter
        self.w.add({"id": "check", "user": "u", "request": "test"})
        driver = for_world(self.w)
        for code, expected in ((429, 1), (500, 1), (429, 2)):
            server.code = code
            with self.w.db:
                self.w.db.execute("UPDATE failures SET retry=0")
            await asyncio.wait_for(
                self.w.run(driver, limit=1, continuous=True), timeout=10
            )
            summary = self.c.state(-1)["rpm"]
            self.assertEqual(summary["total_429_30m"], expected)
            self.assertEqual(summary["points_429"][-1]["actor"], "u")
        for event, base in zip(summary["points_429"], (3, 8), strict=True):
            self.assertEqual(event["retry_after"], 3)
            self.assertTrue(base <= event["delay"] <= base * 1.2)
        self.assertGreater(summary["cooldown_sec"], 0)
        self.assertEqual(summary["actual"], 3)
        self.assertEqual(
            self.w.db.execute("SELECT count(*) FROM turns").fetchone()[0], 0
        )

    @unittest.skipUnless(
        (ROOT / "node_modules/@earendil-works/pi-agent-core").is_dir(),
        "Pi not installed",
    )
    async def test_pi_status(self):
        await self.exercise("pi")

    @unittest.skipUnless((ROOT / ".local/mini/src").is_dir(), "mini not installed")
    async def test_mini_status(self):
        await self.exercise("mini")

    def test_window_history_dedup_and_reopen(self):
        db = self.w.db
        now = time.time()
        with db:
            db.executemany(
                "INSERT INTO rpm_changes(changed,rpm) VALUES(?,?)",
                [(now - 2100, 30), (now - 450, 65), (now - 1, 90)],
            )
            db.executemany(
                """INSERT INTO model_calls(msg,attempt,step,actor,started,ended,status,error)
                    VALUES(1,?,?,'u',?,?,?,?)""",
                [
                    (1, 0, now - 2000, now - 1990, "error", "RateLimited"),
                    (2, 0, now - 1900, now - 1800, "error", "RateLimited"),
                    (3, 0, now - 600, now - 590, "rejected", "RateLimited"),
                    (3, 1, now - 500, now - 400, "error", "RateLimited"),
                    (4, 0, now - 350, now - 300, "error", "ValueError"),
                    (5, 0, now - 80, now - 10, "error", "RateLimited"),
                ],
            )
        with patch("network.rate.time.time", return_value=now):
            self.c.control(dict(op="create"))
            self.assertEqual(self.c.state(-1)["rpm"]["total_429_30m"], 0)
            self.c.control(dict(op="select", id="EXP-001"))
            summary = self.c.state(-1)["rpm"]
            self.assertEqual(summary["total_429_30m"], 2)
            self.assertEqual([x["rpm"] for x in summary["points_429"]], [30, 65])
            self.assertEqual([x["rpm"] for x in summary["rpm_changes"]], [65, 90])
        with patch("network.rate.time.time", return_value=now + 1800):
            self.assertFalse(self.c.state(-1)["rpm"]["points_429"])
            self.assertFalse(self.c.state(-1)["rpm"]["rpm_changes"])
