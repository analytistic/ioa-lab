"""Local-only model routing tests, without external API calls."""

import asyncio
import json
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

from network import call_trace
from network.api import Controller
from network.experiments import ExperimentError
from network.models import Catalog
from network.ray_pool import read_profile
from transport import RateLimited, complete


class PoolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                IOA_MODEL="",
                IOA_API_KEY="",
                IOA_BASE_URL="",
                IOA_DOCKER="0",
            )
        )
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.c = Controller(
            self.root,
            {
                "harness": "pi",
                "model": "test",
                "agents": {
                    "u": {"kind": "user", "identity": "u", "agenda": []},
                    "pa": {"kind": "personal", "identity": "p", "owner": "u"},
                },
            },
            ray_workers=4,
            worker_concurrency=20,
        )
        self.addCleanup(lambda: [w.close() for w in self.c.worlds.values()])
        self.c.select(None)
        self.w = self.c.w
        self.cfg = {
            "op": "model_profile",
            "view": self.c.view_id,
            "model": "test",
            "enabled": True,
            "url": "http://127.0.0.1:1/v1",
            "key": "first-test-secret",
            "key_pool": [{"id": "main", "enabled": True, "rpm": 150}]
            + [
                {"key": f"extra-test-{n}", "enabled": True, "rpm": 150}
                for n in range(4)
            ],
        }
        self.c.control(self.cfg)
        self.c.control({"op": "rpm", "view": self.c.view_id, "value": 750})

    def rows(self):
        return self.c.catalog.pool.public("test")

    def save(self, rows, **extras):
        self.c.control(
            {
                **self.cfg,
                "key": "",
                "key_pool": rows,
                "revision": self.c.catalog.get("test").revision,
                **extras,
            }
        )

    async def call(self, msg, fail=False, actor="pa", model="test"):
        view = {
            "event": {"id": msg, "task": "job"},
            "name": actor,
            "session": {"ip": "a"},
        }
        async with (
            AsyncExitStack() as flight,
            call_trace.record(
                self.w, view, 0, "pi", model, [], flight=flight
            ) as capture,
        ):
            profile = capture["profile"]
            loaded = read_profile(self.c.catalog.path, model, profile.public())
            self.assertEqual(profile.key, loaded.key)
            if fail:
                raise RateLimited(retry_after=60)
            return profile.key

    async def test_five_keys_once_per_round_and_no_secret_leaks(self):
        self.assertEqual(self.w.model_limit, 180)
        actual = await asyncio.gather(*(self.call(i) for i in range(10)))
        self.assertEqual(
            actual[:5], ["first-test-secret"] + [f"extra-test-{n}" for n in range(4)]
        )
        self.assertEqual(actual[:5], actual[5:])
        self.assertEqual([r["actual"] for r in self.rows()], [2] * 5)
        records = list(
            self.w.db.execute("SELECT key_slot,started FROM model_calls ORDER BY id")
        )
        for first, second in zip(records, records[5:]):
            self.assertEqual(first[0], second[0])
            self.assertGreaterEqual(second[1] - first[1], 0.39999)
        public = json.dumps(
            [self.c.state(-1), self.c.report(), list(self.w.db.iterdump())]
        )
        for secret in actual:
            self.assertNotIn(secret, public)
        self.assertEqual(self.c.catalog.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.w.operations.pending)

    async def test_single_key_cooldown_and_restart(self):
        with self.assertRaises(RateLimited):
            await self.call(1, True)
        self.assertEqual(self.w.rate.state()["cooldown_sec"], 0)
        self.assertGreater(self.rows()[0]["cooldown"], 0)
        self.assertEqual(await self.call(2), "extra-test-0")
        self.c.select(None)
        self.c.catalog = Catalog(self.root)
        self.c.select("EXP-001")
        self.w = self.c.w
        self.assertEqual(self.rows()[0]["limited"], 1)
        self.assertGreater(self.rows()[0]["cooldown"], 0)
        self.assertEqual(self.w.rate.state()["cooldown_sec"], 0)
        self.assertEqual(await self.call(3), "extra-test-1")

    async def test_edit_while_queued(self):
        rows = self.rows()
        for r in rows[1:]:
            r["enabled"] = False
        self.save(rows)
        self.assertEqual(self.w.model_limit, 48)
        with self.assertRaises(RateLimited):
            await self.call(1, True)
        job = asyncio.create_task(self.call(2))
        await asyncio.sleep(0.03)
        self.assertEqual(self.w.operations.inference, 0)
        self.assertEqual(self.w.operations.summary()["blocked"], {"rpm": 1})
        self.assertEqual(self.w.rate.waiting["pa"], 1)
        rows = self.rows()
        rows[1]["enabled"] = True
        self.save(rows)
        self.assertEqual(await asyncio.wait_for(job, 1), "extra-test-0")
        old = self.c.catalog.get("test", rows[1]["id"]).public()
        self.save(rows[:1] + rows[2:])
        with self.assertRaises(ValueError):
            read_profile(self.c.catalog.path, "test", old)
        self.assertNotIn("extra-test-0", self.c.catalog.path.read_text())

    def test_guardrails(self):
        rows = self.rows()
        with self.assertRaises(ExperimentError):
            self.save(rows + [{"key": "first-test-secret", "enabled": True, "rpm": 10}])
        with self.assertRaises(ExperimentError):
            self.save(rows, key="new-test", url="https://other.example/v1")
        with self.assertRaises(ExperimentError):
            self.save([dict(r, enabled=False) for r in rows])
        with self.assertRaises(ExperimentError):
            self.save([dict(r, rpm=0) for r in rows])
        self.assertEqual(len(self.rows()), 5)

    def test_rolling_window_and_global_cap(self):
        pool = self.c.catalog.pool
        base = time.time()
        for i in range(150):
            for row in self.rows():
                pool.record("test", row["id"], base + i * 0.4)
        self.assertAlmostEqual(pool.choose("test", base + 59.99)[0], 0.01, places=4)
        self.assertEqual(pool.choose("test", base + 60)[0], 0)
        self.assertEqual(self.w.rate.maximum, 750)
        with self.assertRaises(ValueError):
            self.w.rate.set_limit(755)
        self.save([dict(r, rpm=30) for r in self.rows()])
        self.assertAlmostEqual(pool.choose("test", base + 60)[0], 48, places=4)

    def test_late_wakes_catch_up_within_both_rolling_limits(self):
        self.save(self.rows()[:4])
        rate, pool = self.w.rate, self.c.catalog.pool
        self.assertEqual(rate.limit, 600)
        starts = []
        slots = {r["id"]: [] for r in self.rows()}
        now = time.time()
        with self.w.db:
            for msg in range(1800):
                now += max(rate.delay(now), pool.choose("test", now)[0])
                # Every seventeenth dispatch is delayed by 230 ms.
                now += 0.23 if msg % 17 == 16 else 0.002
                wait, slot = pool.choose("test", now)
                self.assertEqual(wait, 0)
                self.assertEqual(rate.delay(now), 0)
                if starts:
                    self.assertGreaterEqual(now - starts[-1], 0.04999)
                if slots[slot]:
                    self.assertGreaterEqual(now - slots[slot][-1], 0.19999)
                if len(starts) >= 600:
                    self.assertGreaterEqual(now - starts[-600], 60)
                if len(slots[slot]) >= 150:
                    self.assertGreaterEqual(now - slots[slot][-150], 60)
                self.w.db.execute(
                    "INSERT INTO model_calls(msg,actor,attempt,step,started,status) VALUES(?,'pa',1,0,?,'error')",
                    (msg, now),
                )
                rate.record(now)
                pool.record("test", slot, now)
                starts.append(now)
                slots[slot].append(now)
        self.assertLess(starts[-1] - starts[0], 183)
        self.assertTrue(all(len(v) >= 449 for v in slots.values()))

    def test_pacing_resets_on_idle_and_cooldown(self):
        pool = self.c.catalog.pool
        slot = self.rows()[0]["id"]
        base = time.time()
        w = pool.history["test", slot]
        for t in (base, base + 0.6):
            pool.record("test", slot, t)
        self.assertAlmostEqual(w.ready_at(base + 0.6, 150) - base, 0.8, places=5)
        pool.record("test", slot, base + 9)
        self.assertAlmostEqual(w.ready_at(base + 9, 150) - base, 9.4, places=5)
        pool.defer("test", slot, base + 9.2, base + 10)
        self.assertEqual(w.ready_at(base + 9.9, 150), base + 10)
        pool.record("test", slot, base + 10)
        self.assertAlmostEqual(w.ready_at(base + 10, 150) - base, 10.4, places=5)

    async def test_no_head_of_line_across_models(self):
        self.c.control(
            {
                "op": "model_profile",
                "view": self.c.view_id,
                "model": "other",
                "url": self.cfg["url"],
                "enabled": True,
                "key": "another-test",
            }
        )
        self.c.assign_model(["u"], "other")
        now = time.time()
        for r in self.rows():
            self.c.catalog.pool.defer("test", r["id"], now, now + 30)
        job = asyncio.create_task(self.call(1))
        await asyncio.sleep(0.02)
        self.assertEqual(
            await asyncio.wait_for(self.call(2, actor="u", model="other"), 1),
            "another-test",
        )
        self.assertFalse(job.done())
        self.w.rate.stop()
        from network.rate import DispatchStopped

        with self.assertRaises(DispatchStopped):
            await asyncio.wait_for(job, 1)
        self.assertFalse(self.w.operations.pending)

    def test_explicit_quota_only(self):
        for code, delay in [
            ("insufficient_quota", 3600),
            ("rate_limit_exceeded", None),
        ]:
            fail = subprocess.CalledProcessError(
                22,
                "curl",
                output=json.dumps({"error": {"code": code}}),
                stderr="\nIOA_RETRY=\nIOA_HTTP=429\n",
            )
            with (
                patch("transport.subprocess.run", side_effect=fail),
                self.assertRaises(RateLimited) as result,
            ):
                complete({}, profile=self.c.catalog.get("test", "main"))
            self.assertEqual(result.exception.retry_after, delay)

    @unittest.skipUnless(
        (Path("node_modules") / "@earendil-works/pi-agent-core").is_dir(),
        "Pi not installed",
    )
    async def test_pi_worker_uses_selected_credential_over_loopback(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        from network.ray_pool import ExecutionWorker, unpack

        used = []

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                used.append(self.headers.get("Authorization"))
                if used[-1] == "Bearer first-test-secret":
                    self.send_response(429)
                    self.send_header("Retry-After", "45")
                    self.end_headers()
                    self.wfile.write(b'{"error":{"code":"rate_limit_exceeded"}}')
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for delta, finish in [
                    (
                        {
                            "role": "assistant",
                            "content": json.dumps({"to": "pa", "text": "ok"}),
                        },
                        None,
                    ),
                    ({}, "stop"),
                ]:
                    chunk = {
                        "id": "local",
                        "object": "chat.completion.chunk",
                        "model": "test",
                        "choices": [
                            {"index": 0, "delta": delta, "finish_reason": finish}
                        ],
                    }
                    self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                self.wfile.write(b"data: [DONE]\n\n")

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Provider))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addAsyncCleanup(asyncio.to_thread, server.shutdown)
        self.enterContext(
            patch.dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        )
        self.save(
            self.cfg["key_pool"],
            key=self.cfg["key"],
            url=f"http://127.0.0.1:{server.server_port}/v1",
        )
        worker = ExecutionWorker(self.c.catalog.path)
        self.addCleanup(worker.sync_models.shutdown)
        self.addCleanup(worker.sandboxes.shutdown)
        messages = [
            {"role": "system", "content": "test"},
            {"role": "user", "content": "go"},
        ]
        for i in range(5):
            view = {"event": {"id": i + 1, "task": "t"}, "name": "pa"}
            try:
                async with (
                    AsyncExitStack() as flight,
                    call_trace.record(
                        self.w, view, 0, "pi", "test", messages, flight=flight
                    ) as capture,
                ):
                    snapshot = capture["profile"].public()
                    self.assertNotIn("secret", json.dumps(snapshot))
                    reply = await worker.model("pi", "test", messages, snapshot)
                    action, _usage = unpack(reply, capture)
                    self.assertEqual(action["text"], "ok")
            except RateLimited as exc:
                self.assertEqual(i, 0)
                self.assertEqual(exc.retry_after, 45)
        self.assertEqual(
            used,
            ["Bearer first-test-secret"] + [f"Bearer extra-test-{i}" for i in range(4)],
        )
        self.assertEqual([r["limited"] for r in self.rows()], [1, 0, 0, 0, 0])
        self.assertGreater(self.rows()[0]["cooldown"], 0)
        self.assertNotIn("Bearer ", str(list(self.w.db.iterdump())))
