"""Audit a pilot read-only. Only --live calls a provider, in a disposable world."""

import argparse
import asyncio
import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

from network import call_trace, storage
from network.drivers import for_world
from network.world import World
from transport import configured


def summarize(db):
    # A tool call and the subsequent answer can belong to the same attempt.
    counts = Counter()
    for status, error, raw, kind in db.execute("""
        SELECT c.status,c.error,c.output,i.kind FROM model_calls c
        JOIN inbox i ON i.id=c.msg
        WHERE c.id IN (SELECT max(id) FROM model_calls GROUP BY msg,attempt)
    """):
        if error == "ValueError" and kind == "check_in":
            try:
                action = json.loads(raw or "")
            except ValueError:
                action = None
            if (
                isinstance(action, dict)
                and action.get("to") == "silent"
                and action.get("text") == ""
            ):
                error = "empty_silent"
        counts[error or status] += 1
    return {
        "calls": db.execute("SELECT count(*) FROM model_calls").fetchone()[0],
        "attempts": counts.total(),
        "outcomes": dict(counts),
    }


async def replay(world, heads):
    # Do not run the agenda or deliver any follow-up messages. File, code and
    # internet tools are disabled. Memory, local references and ListTasks remain.
    for node in world.agents.values():
        node["workspace"] = node["web"] = False
    model = for_world(world)
    old = world.db.execute("SELECT coalesce(max(id),0) FROM model_calls").fetchone()[0]
    for _ in range(3):
        if not heads:
            break
        views = [(m, world.view(m)) for m in heads]
        results = await asyncio.gather(
            *(model(v) for _, v in views), return_exceptions=True
        )
        retry = set()
        for (m, v), result in zip(views, results):
            try:
                if isinstance(result, BaseException):
                    raise result
                with world.db:
                    await world.commit(m, v, result)
                    world.db.execute("DELETE FROM failures WHERE msg=?", (m["id"],))
                print(m["id"], m["dst"], "accepted", result[0]["to"], flush=True)
            except (RuntimeError, ValueError, TypeError, KeyError, OSError) as err:
                with world.db:
                    call_trace.resolve(world.db, m["id"], error=type(err).__name__)
                print(m["id"], m["dst"], "retry", type(err).__name__, flush=True)
                retry.add(m["id"])
        heads = [m for m in world.heads() if m["id"] in retry]
    calls = world.db.execute(
        "SELECT count(*) FROM model_calls WHERE id>?", (old,)
    ).fetchone()[0]
    print("New model calls", calls, flush=True)


def blocked(db):
    return {
        r[0]
        for r in db.execute("""
        SELECT f.msg FROM failures f JOIN inbox i ON f.msg=i.id
        JOIN tasks t ON t.id=i.task WHERE t.finished=0 AND i.processed IS NULL
    """)
    }


def check(path, live=False):
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "isolated.db"
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as source:
            storage.snapshot(source, copy)
        with World(copy) as world:
            if world.backend != "model":
                raise SystemExit("A model run is required")
            db = world.db
            print(json.dumps(summarize(db), sort_keys=True))
            with db:
                db.execute("UPDATE failures SET retry=0")
            pending = blocked(db)
            heads = world.heads()
            print("Pending retries", sorted(pending))
            print("Eligible messages", [m["id"] for m in heads], flush=True)
            if live and pending:
                if not configured():
                    raise SystemExit("Configure the model provider before using --live")
                asyncio.run(replay(world, [m for m in heads if m["id"] in pending]))
                remaining = blocked(db)
                print("Remaining", sorted(remaining))
                if remaining:
                    raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Send eligible failed messages to the configured model, up to three attempts each.",
    )
    args = parser.parse_args()
    check(args.snapshot, args.live)
