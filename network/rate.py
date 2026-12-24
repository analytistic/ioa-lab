"""One FIFO admission queue per dashboard experiment, across all model adapters."""

import asyncio
import time
from collections import Counter
from contextlib import asynccontextmanager


class DispatchStopped(Exception):
    """The operator stopped the run before this request was sent."""


class ModelRate:
    WINDOW = 30 * 60
    DEFAULT = 120
    MIN, MAX, STEP = 10, 240, 5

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
            "SELECT coalesce(max(cooldown_until),0) FROM model_calls"
        ).fetchone()[0]
        self.waiting = Counter()
        self._queue = asyncio.Lock()
        self._changed = asyncio.Event()
        self._stopped = False

    def set_limit(self, value):
        if (
            type(value) is not int
            or not self.MIN <= value <= self.MAX
            or value % self.STEP
        ):
            raise ValueError("Invalid RPM")
        if value == self.limit:
            return
        with self.db:
            self.db.execute(
                "INSERT INTO rpm_changes(changed,rpm) VALUES(?,?)", (time.time(), value)
            )
        self.limit = value
        self._changed.set()

    def defer(self, until):
        # Pauses dispatch only. Active requests and non-model work continue.
        if until > self.cooldown:
            self.cooldown = until
            self._changed.set()

    def start(self):
        self._stopped = False

    def stop(self):
        self._stopped = True
        self._changed.set()

    def state(self):
        now = time.time()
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
            max=self.MAX,
            step=self.STEP,
        )

    def delay(self, now):
        # Space calls evenly and respect the rolling window after a reduction,
        # a restart or a switch back to this experiment.
        recent = self.db.execute(
            "SELECT started FROM model_calls WHERE started>? ORDER BY started DESC LIMIT ?",
            (now - 60, self.limit),
        ).fetchall()
        if not recent:
            return max(0, self.cooldown - now)
        next_time = recent[0][0] + 60 / self.limit
        if len(recent) == self.limit:
            next_time = max(next_time, recent[-1][0] + 60)
        return max(0, next_time - now, self.cooldown - now)

    @asynccontextmanager
    async def admit(self, actor):
        # Only the head sleeps on a timer. The mutex is released as soon as
        # the call is recorded, before any provider or tool I/O.
        self.waiting[actor] += 1
        try:
            async with self._queue:
                while not self._stopped:
                    delay = self.delay(time.time())
                    if not delay:
                        yield
                        return
                    self._changed.clear()
                    try:
                        await asyncio.wait_for(self._changed.wait(), delay)
                    except TimeoutError:
                        pass
                raise DispatchStopped
        finally:
            self.waiting[actor] -= 1
            if not self.waiting[actor]:
                del self.waiting[actor]
