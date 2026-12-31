"""Rolling model quota shared by the experiments attached to one queue."""

import time
from collections import Counter
from contextlib import asynccontextmanager

from .admission import DispatchStopped as DispatchStopped
from .admission import ReadyQueue
from .pacing import Pacer


class ModelRate:
    WINDOW = 30 * 60
    DEFAULT = 120
    MIN, MAX, STEP = 10, 240, 5
    world = None

    def __init__(self, db):
        self.db = db
        with db:
            db.execute("CREATE INDEX IF NOT EXISTS call_time ON model_calls(started)")
            db.execute("""CREATE TABLE IF NOT EXISTS rpm_changes(
                    id INTEGER PRIMARY KEY, changed REAL NOT NULL, rpm INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS rpm_changed ON rpm_changes(changed)")
            db.execute("""CREATE INDEX IF NOT EXISTS rate_limited_at ON model_calls(ended)
                          WHERE status='error' AND error='RateLimited'""")
        saved = db.execute(
            "SELECT rpm FROM rpm_changes ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.limit = saved[0] if saved else self.DEFAULT
        self.cooldown = db.execute(
            "SELECT coalesce(max(cooldown_until),0) FROM model_calls WHERE key_slot IS NULL AND status='error' AND error='RateLimited'"
        ).fetchone()[0]
        self.waiting = Counter()
        self.queue = ReadyQueue()
        self.pacer = Pacer()
        self.stopped = False
        self.group = (self,)

    @classmethod
    def for_world(cls, world):
        rate = cls(world.db)
        rate.bind(world)
        initial = world.config.get("study", {}).get("rpm")
        if (
            initial is not None
            and not world.db.execute("SELECT 1 FROM rpm_changes LIMIT 1").fetchone()
        ):
            rate.set_limit(
                min(initial, rate.maximum)
                if world.catalog and world.catalog.pool.capacity
                else initial
            )
        return rate

    def bind(self, world):
        self.world = world
        if world.catalog:
            world.catalog.pool.restore(self.db)

    def route_delay(self, actor, now):
        w = self.world
        if not w or not w.catalog or not w.catalog.pool.routes:
            return 0.0
        model = w.agents[actor].get("model") or w.config.get("model")
        return w.catalog.pool.choose(model, now)[0]

    @property
    def maximum(self):
        if not self.world or not self.world.catalog:
            return self.MAX
        capacity = self.world.catalog.pool.capacity
        return max(self.MIN, capacity - capacity % self.STEP) if capacity else self.MAX

    def refresh(self):
        if self.limit > self.maximum:
            self.set_limit(self.maximum)
        else:
            self.queue.wake()

    @staticmethod
    def share(*rates, limit=None):
        """Link idle experiments. Stops and per-actor wait counters stay local."""
        if not rates or any(rate.waiting for rate in rates):
            raise ValueError("Expected idle rate controllers")
        cooldown = max(r.cooldown for r in rates)
        pacer = Pacer()
        for rate in rates:
            rate.group = rates
            rate.queue = rates[0].queue
            rate.pacer = pacer
            rate.cooldown = cooldown
        rates[0].set_limit(rates[0].limit if limit is None else limit)

    def set_limit(self, value):
        if (
            type(value) is not int
            or not self.MIN <= value <= self.maximum
            or value % self.STEP
        ):
            raise ValueError("Invalid RPM")
        if all(rate.limit == value for rate in self.group):
            self.queue.wake()
            return
        now = time.time()
        pacer = Pacer()
        for rate in self.group:
            rate.pacer = pacer
            if rate.limit != value:
                with rate.db:
                    rate.db.execute(
                        "INSERT INTO rpm_changes(changed,rpm) VALUES(?,?)", (now, value)
                    )
                rate.limit = value
        self.queue.wake()

    def defer(self, until):
        if until > self.cooldown:
            pacer = Pacer()
            for rate in self.group:
                rate.pacer = pacer
                rate.cooldown = until
            self.queue.wake()

    def start(self):
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.queue.wake()

    def state(self):
        now = time.time()
        out = self._local_state(now)
        if len(self.group) > 1:
            out["local_actual"] = out["actual"]
            for other in self.group:
                if other is self:
                    continue
                peer = other._local_state(now)
                for key in ("actual", "total_429_30m", "waiting"):
                    out[key] += peer[key]
                out["points_429"].extend(peer["points_429"])
            out["points_429"].sort(key=lambda point: point["ts"])
        return out

    def _local_state(self, now):
        count = self.db.execute(
            "SELECT count(*) FROM model_calls WHERE started>? AND started<=?",
            (now - 60, now),
        ).fetchone()[0]
        # Attribute a failure to the setting at dispatch, even when the
        # operator changes the limit while the provider is responding.
        points = [
            dict(row)
            for row in self.db.execute(
                """
            SELECT c.ended AS ts,c.actor,c.msg,c.retry_delay AS delay,c.retry_after,
                   coalesce((SELECT rpm FROM rpm_changes WHERE changed<=c.started
                             ORDER BY changed DESC,id DESC LIMIT 1),?) AS rpm
            FROM model_calls c
            WHERE c.status='error' AND c.error='RateLimited' AND c.ended>? AND c.ended<=?
            ORDER BY c.ended,c.id
        """,
                (self.DEFAULT, now - self.WINDOW, now),
            )
        ]
        changes = [
            dict(row)
            for row in self.db.execute(
                "SELECT changed AS ts,rpm FROM rpm_changes WHERE changed>? AND changed<=? ORDER BY changed,id",
                (now - self.WINDOW, now),
            )
        ]
        return dict(
            now=now,
            window_sec=self.WINDOW,
            total_429_30m=len(points),
            points_429=points,
            rpm_changes=changes,
            limit=self.limit,
            actual=count,
            cooldown_sec=max(0, self.cooldown - now),
            waiting=self.waiting.total(),
            by_actor=dict(self.waiting),
            min=self.MIN,
            max=self.maximum,
            step=self.STEP,
        )

    def record(self, started):
        self.pacer.record(started, self.limit)

    def delay(self, now):
        # The hard window is always based on actual starts, including failures.
        # For one experiment read only the two boundary timestamps from the
        # index, rather than copying every call into Python on every wake-up.
        if len(self.group) == 1:
            last, edge = self.db.execute(
                """SELECT (SELECT max(started) FROM model_calls),
                          (SELECT started FROM model_calls
                           ORDER BY started DESC LIMIT 1 OFFSET ?)""",
                (self.limit - 1,),
            ).fetchone()
        else:
            recent = sorted(
                (
                    r[0]
                    for rate in self.group
                    for r in rate.db.execute(
                        "SELECT started FROM model_calls WHERE started>? ORDER BY started DESC LIMIT ?",
                        (now - 60, self.limit),
                    )
                ),
                reverse=True,
            )
            last = recent[0] if recent else None
            edge = recent[self.limit - 1] if len(recent) >= self.limit else None
        next_time = self.cooldown
        if last is not None and last > now - 60:
            next_time = max(next_time, self.pacer.ready_at(last, self.limit))
        if edge is not None:
            next_time = max(next_time, edge + 60)
        return max(0, next_time - now)

    @asynccontextmanager
    async def admit(self, actor, *, available=lambda: True):
        self.waiting[actor] += 1
        try:
            async with self.queue.turn(actor, available, self):
                yield
        finally:
            self.waiting[actor] -= 1
            if not self.waiting[actor]:
                del self.waiting[actor]
