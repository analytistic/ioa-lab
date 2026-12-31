"""Process boundaries, concurrent session I/O and durable workspace identity."""

import asyncio
import json
import os
import subprocess
import tempfile
import threading
import unittest
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from network import workspace
from network.drivers import for_world
from network.models import Catalog
from network.rate import ModelRate
from network.ray_pool import ExecutionWorker, RayPool, _get_runtime
from network.worker_config import WorkerConfig
from network.world import World
from tests.test_adapters import Stub


def contact(i, mode="organization"):
    return dict(
        name="desk",
        role="public",
        service_mode=mode,
        session=dict(ip=f"10.0.0.{i}", contextId=f"case-{i}"),
        event=dict(kind="request", id=i),
    )


class SleepingWorker(ExecutionWorker):
    async def sandbox(self, delay):
        return await self.model(delay)

    async def model(self, delay):
        await asyncio.sleep(delay)
        return {"pid": os.getpid(), "result": "ok"}


class RuntimeLifetime(unittest.TestCase):
    def test_bootstrap_thread_survives_closing_the_first_event_loop(self):
        with patch("network.ray_pool.runtime", threading.current_thread):
            first = asyncio.run(_get_runtime())
            self.assertTrue(first.is_alive())
            self.assertIsNot(first, threading.current_thread())
            self.assertIs(asyncio.run(_get_runtime()), first)


class RayWorkers(unittest.IsolatedAsyncioTestCase):
    async def test_hot_resize_drains_busy_sandbox_without_replay(self):
        await self.nodes.close()
        with patch("network.ray_pool.ExecutionWorker", SleepingWorker):
            pool = await RayPool(1, concurrency=1).start()
        self.addAsyncCleanup(pool.close)
        original = pool.pids[0]
        pool.configure(WorkerConfig(2, 1))
        await asyncio.wait_for(pool.resizing, 20)
        self.assertEqual(len(pool.pids), 2, pool.error)
        one = asyncio.create_task(pool.call(contact(1), "model", 0.05))
        two = asyncio.create_task(pool.call(contact(2), "sandbox", 0.45))
        await asyncio.sleep(0)
        extra = asyncio.create_task(pool.call(contact(3), "model", 0))
        await asyncio.sleep(0)
        self.assertEqual(pool.load, [1, 1])
        self.assertIsNone(pool.pid(3))
        pool.configure(WorkerConfig(1, 1))
        self.assertTrue(pool.stats()[1]["draining"])
        self.assertEqual(pool.stats()[1]["sandbox"], 1)
        self.assertEqual(await one, "ok")
        self.assertEqual(await extra, "ok")
        self.assertEqual(await two, "ok")
        if pool.resizing:
            await pool.resizing
        self.assertEqual(pool.pids, [original])
        self.assertFalse(pool.reservations)

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = Path(tmp.name) / ".env"
        self.nodes = await RayPool(1, self.env).start()
        self.addAsyncCleanup(self.nodes.close)

    async def test_lost_worker_does_not_block_other_nodes(self):
        await self.nodes.close()
        with patch("network.ray_pool.ExecutionWorker", SleepingWorker):
            pool = await RayPool(2).start()
        self.addAsyncCleanup(pool.close)
        original = pool.pids.copy()
        hung = asyncio.create_task(pool.call(contact(1), "model", 60))
        await asyncio.sleep(0.15)
        self.assertEqual(pool.pid(1), original[0])
        self.assertEqual(
            await asyncio.wait_for(pool.call(contact(2), "model", 0), 3), "ok"
        )
        await asyncio.to_thread(pool.ray.kill, pool.handles[0], no_restart=False)
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(hung, 6)
        async with asyncio.timeout(12):
            while True:
                try:
                    pid = await pool.handles[0].ready.remote()
                    if pid != original[0]:
                        break
                except pool.ray.exceptions.RayError:
                    pass
                await asyncio.sleep(0.1)
        self.assertEqual(await pool.call(contact(3), "model", 0), "ok")
        self.assertEqual(pool.pids, [pid, original[1]])
        self.assertFalse(pool.reservations)
        self.assertEqual(pool.load, [0, 0])

    async def test_single_worker_full_delegation_round_trip(self):
        await self.nodes.close()

        class Chain(Stub):
            def action(self, request):
                content = request["messages"][-1]["content"]
                v = json.loads(
                    content[0]["text"] if isinstance(content, list) else content
                )
                next_hop = {
                    ("u", "start"): "pa",
                    ("pa", "dialogue"): "b",
                    ("pa", "continue"): "wait",
                    ("b", "request"): "c",
                    ("c", "request"): "b",
                    ("b", "reply"): "pa",
                    ("pa", "reply"): "u",
                    ("u", "dialogue"): "done",
                }
                return dict(to=next_hop[v["name"], v["event"]["kind"]], text="ok")

        cfg = {
            "model": "hy4",
            "harness": "pi",
            "agents": {
                "u": dict(
                    kind="user", identity="u", agenda=["question"], user_checkins=False
                ),
                "pa": dict(kind="personal", owner="u", identity="pa"),
                "b": dict(kind="public", identity="b"),
                "c": dict(kind="public", identity="c"),
            },
        }
        with ThreadingHTTPServer(("127.0.0.1", 0), Chain) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.env.write_text(
                    f"IOA_MODEL=hy4\nIOA_BASE_URL=http://127.0.0.1:{server.server_port}/v1\nIOA_API_KEY=local-test\n"
                )
                with World(self.env.parent / "test.db", cfg, backend="model") as world:
                    world.rate = ModelRate(world.db)
                    world.rate.set_limit(240)
                    world.catalog = Catalog(self.env.parent)
                    await asyncio.wait_for(
                        world.run(for_world(world), ray_workers=1, limit=16), 25
                    )
                    self.assertTrue(world.completed())
                    self.assertEqual(
                        world.db.execute(
                            "select count(*) from delegates where closed is not null"
                        ).fetchone()[0],
                        1,
                    )
                    self.assertFalse(world.operations.external.total())
                    self.assertIsNone(world.executors)
                    self.assertNotIn("local-test", "".join(world.db.iterdump()))
            finally:
                await asyncio.to_thread(server.shutdown)
                thread.join()

    async def test_concurrent_contacts_share_process_but_not_call_data(self):
        # Both HTTP calls have to start before either can finish.
        barrier = threading.Barrier(3, timeout=12)

        class ParallelStub(Stub):
            def do_POST(self):
                barrier.wait()
                super().do_POST()

        with ThreadingHTTPServer(("127.0.0.1", 0), ParallelStub) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.env.write_text(
                    f"IOA_MODEL=hy4\nIOA_BASE_URL=http://127.0.0.1:{server.server_port}/v1\nIOA_API_KEY=local-test\n"
                )
                profile = Catalog(self.env.parent).get("hy4")
                self.assertNotEqual(self.nodes.pids[0], os.getpid())

                async def query(i):
                    view = contact(i)
                    if i == 3:
                        view["name"] = "other"
                    capture = {"tag": i}
                    messages = [
                        dict(role="system", content="Test"),
                        dict(role="user", content=str(i)),
                    ]
                    action, _ = await self.nodes.generate(
                        view, "pi", "hy4", messages, profile, capture
                    )
                    self.assertEqual(action, dict(to="venue", text="测试"))
                    self.assertEqual(json.loads(capture["output"]), action)
                    self.assertEqual(capture["tag"], i)
                    self.assertNotIn("local-test", str(capture))

                await asyncio.gather(query(1), query(2), query(3))
                self.assertFalse(self.nodes.reservations)
                self.assertEqual(self.nodes.load, [0])
                self.assertEqual(len(self.nodes.pids), 1)
                self.env.write_text(
                    self.env.read_text()
                    + "IOA_PROFILE_1_MODEL=hy4\nIOA_PROFILE_1_BASE_URL=http://127.0.0.1:1/v1\n"
                )
                with self.assertRaises(ValueError):
                    await self.nodes.generate(contact(1), "pi", "hy4", [], profile, {})
            finally:
                await asyncio.to_thread(server.shutdown)
                thread.join()

    @unittest.skipUnless(
        os.getenv("IOA_TEST_DOCKER") == "1", "Docker integration disabled"
    )
    async def test_workspace_scope_survives_concurrency_and_restart(self):
        ns = "host-test-" + uuid.uuid4().hex
        views = [
            contact(i, mode) for mode in ("organization", "individual") for i in (1, 2)
        ]
        for i, v in enumerate(views):
            v["event"]["id"] = i + 1
        volumes = {workspace.volume(ns, v) for v in views}
        self.assertEqual(len(volumes), 3)

        async def shell(view, cmd):
            result = await self.nodes.sandbox(view, ns, "shell", cmd)
            self.assertEqual(result["exit_code"], 0, result)
            self.assertEqual(result["volume"], workspace.volume(ns, view))
            return result["output"].strip()

        try:
            a, b, x, y = views
            await asyncio.gather(
                shell(a, "echo A > note"),
                shell(b, "echo B > note"),
                shell(x, "echo X > x.txt"),
                shell(y, "echo Y > y.txt"),
            )
            await self.nodes.close()
            await self.nodes.start()
            results = await asyncio.gather(
                shell(a, "cat note"),
                shell(b, "cat note"),
                shell(x, "cat y.txt"),
                shell(y, "cat x.txt"),
            )
            self.assertEqual(results, ["A", "B", "Y", "X"])
        finally:
            await asyncio.to_thread(
                subprocess.run,
                ["docker", "volume", "rm", *volumes],
                capture_output=True,
                timeout=20,
                check=True,
            )
