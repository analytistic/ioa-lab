"""Read-only dashboard scoring for frozen longitudinal banks.

Keep the reference table in the API observer. Only the aggregate counts leave it.
"""

import json
import sqlite3
from contextlib import closing

from .publisher import fingerprint


def exact(record, expected):
    """Same field-wise JSON comparison as bank.grade(..., mode='work')."""
    try:
        fields = json.loads(record)
        return (
            isinstance(fields, dict)
            and bool(expected)
            and all(
                fields.get(k) is not None
                and json.dumps(fields[k], allow_nan=False)
                == json.dumps(value, allow_nan=False)
                for k, value in expected.items()
            )
        )
    except (ValueError, TypeError, RecursionError):
        return False


class Accuracy:
    @classmethod
    def load(cls, calendar, folders):
        for folder in folders:
            manifest = folder / "freeze.json"
            keys = folder / "evaluation.sqlite"
            if not manifest.is_file() or not keys.is_file():
                continue
            try:
                frozen = json.loads(manifest.read_bytes())
                if (
                    frozen["execution"] != calendar["bank"]
                    or frozen["graph"] != calendar["graph"]
                    or fingerprint(keys) != frozen["evaluation"]
                ):
                    continue
                uri = keys.resolve().as_uri() + "?mode=ro&immutable=1"
                with closing(sqlite3.connect(uri, uri=True)) as db:
                    rows = db.execute("""SELECT ticket, json_extract(record,'$.step'),
                                             json_extract(record,'$.work') FROM keys""")
                    lookup = {
                        ticket: (step, json.loads(work)) for ticket, step, work in rows
                    }
                if lookup and len(lookup) == frozen.get(
                    "unique_tasks", frozen["tasks"]
                ):
                    return cls(lookup)
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
                continue
        return None

    def __init__(self, lookup):
        self.lookup = lookup
        self.periods = [
            {"step": i, "correct": 0, "scored": 0, "unfiled": 0}
            for i in range(1, max(step for step, _ in lookup.values()) + 1)
        ]
        self.filing = self.event = 0
        self.seen = set()

    def read(self, db):
        # Work is sealed on first filing. Later chat and user closure must not
        # grade it again. Different users can legitimately have the same ticket.
        for rowid, task, ticket, record in db.execute(
            """
            SELECT w.rowid,w.task,d.ticket,w.record FROM study_work w
            JOIN study_dispatch d ON d.task=w.task WHERE w.rowid>? ORDER BY w.rowid
        """,
            (self.filing,),
        ):
            self._count(task, ticket, record)
            self.filing = rowid
        hi = db.execute("SELECT coalesce(max(id),0) FROM observations").fetchone()[0]
        if hi > self.event:
            for task, ticket in db.execute(
                """
                SELECT o.task,d.ticket FROM observations o
                JOIN study_dispatch d ON d.task=o.task JOIN tasks t ON t.id=o.task
                WHERE o.id>? AND o.id<=? AND o.kind='done' AND o.actor=t.owner
            """,
                (self.event, hi),
            ):
                self._count(task, ticket, None)
            self.event = hi
        return {
            "correct": sum(p["correct"] for p in self.periods),
            "scored": len(self.seen),
            "unfiled": sum(p["unfiled"] for p in self.periods),
            "periods": [p.copy() for p in self.periods],
        }

    def _count(self, task, ticket, record):
        if task in self.seen:
            return
        step, work = self.lookup[ticket]
        period = self.periods[step - 1]
        period["scored"] += 1
        period["unfiled"] += int(record is None)
        period["correct"] += int(exact(record, work))
        self.seen.add(task)
