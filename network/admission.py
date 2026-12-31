"""Single-loop admission. Hold a turn only until the operation is registered."""

import asyncio
import time
from collections import Counter, OrderedDict, deque
from contextlib import AsyncExitStack, asynccontextmanager
from math import ceil
from statistics import median


class DispatchStopped(Exception):
    """The operator stopped the run before this request was sent."""


class ReadyQueue:
    """Round-robin among actors, oldest eligible request first within an actor."""

    def __init__(self):
        self.pending = OrderedDict()
        self.selected = None
        self.timer = None

    def wake(self):
        if self.selected is not None:
            return
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        # Paired experiments use the same queue and the same rolling RPM limit.
        now = time.time()
        global_wait = None
        earliest = None
        for (rate, actor), group in self.pending.items():
            if rate is not None:
                if rate.stopped:
                    for ticket in group:
                        ticket.set()
                    continue
                if global_wait is None:
                    global_wait = rate.delay(now)
                wait = global_wait or rate.route_delay(actor, now)
                if wait:
                    earliest = min(wait, earliest) if earliest is not None else wait
                    continue
            for ticket, available in group.items():
                if available():
                    self.selected = ticket
                    ticket.set()
                    return
        if earliest is not None:
            self.timer = asyncio.get_running_loop().call_later(earliest, self.wake)

    @asynccontextmanager
    async def turn(self, actor, available, rate=None):
        key = (rate, actor)
        ticket = asyncio.Event()
        group = self.pending.setdefault(key, {})
        group[ticket] = available
        try:
            while True:
                # A new actor can use another model while the first pool cools.
                self.wake()
                await ticket.wait()
                if rate is not None and rate.stopped:
                    raise DispatchStopped
                now = time.time()
                if available() and (
                    rate is None
                    or (not rate.delay(now) and not rate.route_delay(actor, now))
                ):
                    yield
                    return
                # A tool or capacity change won the race. Keep both the actor's
                # place in the rotation and this request's original arrival order.
                ticket.clear()
                self.selected = None
        finally:
            del group[ticket]
            if not group:
                del self.pending[key]
            elif self.selected is ticket:
                self.pending.move_to_end(key)
            if self.selected is ticket:
                self.selected = None
            self.wake()


class Operations:
    """Only running operations consume a node position, never a parked session."""

    def __init__(self, world):
        self.world = world
        self.external = Counter()
        self.inference = 0
        self.unmetered = ReadyQueue()
        self.pending = {}
        self.recent = deque(maxlen=1024)

    def summary(self):
        """Current primary blocker, plus end-to-end waits for recent model starts."""
        now = time.monotonic()
        rate = self.world.rate
        throttled = bool(self.pending and rate and rate.delay(time.time()))
        counts = Counter()
        for sandbox, blocked, actor in self.pending.values():
            reason = blocked()
            if reason is None:
                reason = (
                    "rpm"
                    if not sandbox
                    and (throttled or (rate and rate.route_delay(actor, time.time())))
                    else "ready"
                )
            counts[reason] += 1
        waits = sorted(wait for t, wait in self.recent if now - t <= 60)
        return dict(
            waiting=len(self.pending),
            blocked=dict(counts),
            samples=len(waits),
            median=round(median(waits), 2) if waits else None,
            p95=round(waits[ceil(0.95 * len(waits)) - 1], 2) if waits else None,
        )

    def wake(self):
        self.unmetered.wake()
        if self.world.rate is not None:
            self.world.rate.queue.wake()

    @asynccontextmanager
    async def reserve(self, view, flight, *, sandbox=False):
        world = self.world
        actor = view["name"]
        msg = view["event"]["id"]
        pool = world.executors
        external = pool is not None and bool(view.get("session", {}).get("ip"))
        slots = world.sandbox_slots if sandbox else world.model_slots
        rate = None if sandbox else world.rate

        def blocked():
            if pool and actor in world.paused and not sandbox:
                return "paused"
            if (
                external
                and self.external[actor] >= world.agents[actor]["max_parallel_ips"]
            ):
                return "node"
            if not sandbox and self.inference >= getattr(world, "model_limit", 48):
                return "model"
            if slots.locked():
                return "sandbox" if sandbox else "model"
            if pool and not pool.available():
                return "worker"
            return None

        def available():
            return blocked() is None

        def release():
            # Restore every counter before waking either queue.
            slots.release()
            if not sandbox:
                self.inference -= 1
            if external:
                self.external[actor] -= 1
                world.activity.release(msg)
            if pool:
                pool.release(msg)
            else:
                self.wake()

        gate = (
            rate.admit(actor, available=available)
            if rate
            else self.unmetered.turn(actor, available)
        )
        start = time.monotonic()
        self.pending[msg] = sandbox, blocked, actor
        try:
            async with gate:
                self.pending.pop(msg, None)
                if flight is not None:
                    # No other coroutine can take a checked slot before acquire.
                    if pool:
                        pool.reserve(msg, sandbox)
                    await slots.acquire()
                    if not sandbox:
                        self.inference += 1
                    flight.callback(release)
                    if external:
                        self.external[actor] += 1
                        world.activity.claim(msg)
                    if not sandbox:
                        now = time.monotonic()
                        self.recent.append((now, now - start))
                yield
        finally:
            self.pending.pop(msg, None)

    @asynccontextmanager
    async def sandbox(self, view):
        async with AsyncExitStack() as flight:
            async with self.reserve(view, flight, sandbox=True):
                pass
            yield
