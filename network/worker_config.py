"""Per-experiment dispatch limits and a durable history of live changes."""

import time
from dataclasses import dataclass

MODEL_SLOTS = 48
POOL_MODEL_SLOTS = 180
SANDBOX_SLOTS = 8
MAX_CONCURRENCY = MODEL_SLOTS + SANDBOX_SLOTS
MAX_WORKERS = 64


def worker_argument(parser):
    parser.add_argument(
        "--ray-workers",
        type=int,
        default=1,
        choices=range(1, MAX_WORKERS + 1),
        metavar="N",
        help="Local Ray actors per model run (1 to 64, default 1)",
    )
    parser.add_argument(
        "--worker-concurrency",
        type=int,
        default=MAX_CONCURRENCY,
        choices=range(1, MAX_CONCURRENCY + 1),
        metavar="N",
        help="Maximum combined model and sandbox operations per Ray worker",
    )


@dataclass(frozen=True)
class WorkerConfig:
    workers: int = 1
    concurrency: int = MAX_CONCURRENCY

    def __post_init__(self):
        if type(self.workers) is not int or not 1 <= self.workers <= MAX_WORKERS:
            raise ValueError(f"Worker 数量须为 1 到 {MAX_WORKERS} 的整数")
        if (
            type(self.concurrency) is not int
            or not 1 <= self.concurrency <= MAX_CONCURRENCY
        ):
            raise ValueError(
                f"每个 Worker 的并发上限须为 1 到 {MAX_CONCURRENCY} 的整数"
            )

    def public(self, *, model_limit=MODEL_SLOTS):
        return dict(
            workers=self.workers,
            concurrency=self.concurrency,
            max_workers=MAX_WORKERS,
            max_concurrency=MAX_CONCURRENCY,
            model_limit=model_limit,
            sandbox_limit=SANDBOX_SLOTS,
        )

    @classmethod
    def load(cls, db, default):
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_changes'"
        ).fetchone():
            row = db.execute(
                "SELECT workers, concurrency FROM worker_changes ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row:
                return cls(*row)
        return default

    def record(self, db, reason):
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS worker_changes(
                id INTEGER PRIMARY KEY, changed REAL NOT NULL, reason TEXT NOT NULL,
                workers INTEGER NOT NULL, concurrency INTEGER NOT NULL, last_call INTEGER)""")
            db.execute(
                """INSERT INTO worker_changes(changed,reason,workers,concurrency,last_call)
                VALUES(?,?,?,?,(SELECT max(id) FROM model_calls))""",
                (time.time(), reason, self.workers, self.concurrency),
            )
