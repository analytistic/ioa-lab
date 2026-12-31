"""Resource waits, local lane independence and dispatch fairness."""

import asyncio
import unittest
from contextlib import AsyncExitStack, asynccontextmanager
from types import SimpleNamespace

from network.activity import Activity
from network.admission import Operations, ReadyQueue
from network.ray_pool import RayPool, Worker
from network.worker_config import WorkerConfig


class Scheduling(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = SimpleNamespace(
            executors=RayPool(1),
            paused=set(),
            rate=None,
            activity=Activity(),
            model_slots=asyncio.BoundedSemaphore(48),
            sandbox_slots=asyncio.BoundedSemaphore(8),
            agents={node: dict(max_parallel_ips=5) for node in ("a", "b")},
        )
        self.ops = Operations(self.w)
        self.w.executors.workers.append(Worker(None, 1))
        self.w.executors.wake = self.ops.wake

    def view(self, actor, i, external=True):
        req = dict(id=i, channel=str(i) if external else "main", dst=actor)
        view = dict(
            name=actor, event=req, session=dict(ip=str(i) if external else None)
        )
        self.w.activity.start(req, view, "model", queued=True)
        return view

    @asynccontextmanager
    async def model(self, view):
        async with AsyncExitStack() as flight:
            async with self.ops.reserve(view, flight):
                pass
            yield

    async def test_busy_node_cannot_block_others_or_main(self):
        async with AsyncExitStack() as busy:
            for i in range(5):
                await busy.enter_async_context(self.model(self.view("a", i)))
            self.assertEqual(self.ops.external["a"], 5)

            async def blocked():
                async with self.model(self.view("a", 6)):
                    return True

            sixth = asyncio.create_task(blocked())
            await asyncio.sleep(0)
            self.assertFalse(sixth.done())
            async with asyncio.timeout(1):
                async with (
                    self.model(self.view("a", 7, False)),
                    self.model(self.view("b", 8)),
                ):
                    self.assertEqual(dict(self.ops.external), {"a": 5, "b": 1})
                async with self.ops.sandbox(self.view("b", 9)):
                    self.assertEqual(self.ops.external["b"], 1)
            self.assertFalse(sixth.done())
        self.assertTrue(await asyncio.wait_for(sixth, 1))
        self.assertFalse(self.ops.external.total())
        self.assertFalse(self.ops.unmetered.pending)

    async def test_worker_limit_changed_while_waiting(self):
        pool = self.w.executors
        pool.configure(WorkerConfig(1, 1))
        allow = asyncio.Event()

        async def tool():
            async with self.ops.sandbox(self.view("b", 2)):
                await allow.wait()

        async with self.model(self.view("a", 1)):
            second = asyncio.create_task(tool())
            await asyncio.sleep(0)
            self.assertEqual(self.ops.summary()["blocked"], {"worker": 1})
            self.assertEqual(self.ops.external["b"], 0)
            pool.configure(WorkerConfig(1, 2))
            await asyncio.sleep(0)
            self.assertEqual(pool.load, [2])
            pool.configure(WorkerConfig(1, 1))
            self.assertFalse(pool.available())
            allow.set()
            await asyncio.wait_for(second, 1)
            self.assertEqual(pool.load, [1])
            self.assertFalse(pool.available())
        self.assertTrue(pool.available())
        self.assertEqual(self.ops.summary()["samples"], 1)
        self.assertFalse(self.ops.pending)

    async def test_queue_rotates_nodes_and_can_cancel_a_waiter(self):
        queue = ReadyQueue()
        order = []
        go = False

        async def run(name, i):
            async with queue.turn(name, lambda: go):
                order.append(i)

        pending = [asyncio.create_task(run(n, i)) for i, n in enumerate("aaabbc")]
        await asyncio.sleep(0)
        pending[1].cancel()
        await asyncio.gather(pending[1], return_exceptions=True)
        go = True
        queue.wake()
        await asyncio.wait_for(
            asyncio.gather(*[p for p in pending if not p.cancelled()]), 1
        )
        self.assertEqual(order, [0, 3, 5, 2, 4])
        self.assertFalse(queue.pending)

    async def test_losing_a_slot_keeps_the_original_turn(self):
        queue = ReadyQueue()
        available = False
        order = []

        async def request(actor, msg):
            async with queue.turn(actor, lambda: available):
                order.append(msg)

        jobs = [asyncio.create_task(request(actor, i)) for i, actor in enumerate("aab")]
        await asyncio.sleep(0)
        # Capacity shrinks between notification and the selected task resuming.
        available = True
        queue.wake()
        available = False
        await asyncio.sleep(0)
        self.assertFalse(order)
        available = True
        queue.wake()
        await asyncio.wait_for(asyncio.gather(*jobs), 1)
        self.assertEqual(order, [0, 2, 1])

    async def test_rpm_waiters_do_not_hold_worker_slots_and_drain_in_order(self):
        from network.rate import ModelRate

        class Gate(ModelRate):
            def __init__(self):
                from collections import Counter

                self.waiting = Counter()
                self.stopped = False
                self.queue = ReadyQueue()
                self.hold = True

            def delay(self, now):
                return 300 if self.hold else 0

        rate = self.w.rate = Gate()
        pool = self.w.executors
        pool.configure(WorkerConfig(1, 1))
        seen = []

        async def request(msg):
            async with self.model(self.view("a", msg)):
                seen.append(msg)
                await asyncio.sleep(0)

        jobs = [asyncio.create_task(request(i)) for i in range(100)]
        await asyncio.sleep(0)
        self.assertEqual(self.ops.summary()["blocked"], {"rpm": 100})
        self.assertFalse(pool.reservations)
        self.assertFalse(self.ops.external)
        async with self.ops.sandbox(self.view("b", 100)):
            rate.hold = False
            rate.queue.wake()
            self.assertEqual(self.ops.summary()["blocked"], {"worker": 100})
        await asyncio.wait_for(asyncio.gather(*jobs), 5)
        self.assertEqual(seen, list(range(100)))
        self.assertFalse(pool.reservations)
        self.assertFalse(rate.waiting)
        self.assertFalse(rate.queue.pending)

    async def test_model_capacity_does_not_serialise_docker(self):
        self.w.model_slots = asyncio.BoundedSemaphore(1)

        async def second():
            async with self.model(self.view("b", 2)):
                return True

        async with self.model(self.view("a", 1)):
            waiting = asyncio.create_task(second())
            await asyncio.sleep(0)
            async with asyncio.timeout(1), self.ops.sandbox(self.view("a", 3)):
                self.assertFalse(waiting.done())
        self.assertTrue(await asyncio.wait_for(waiting, 1))
        self.assertFalse(self.w.model_slots.locked())
