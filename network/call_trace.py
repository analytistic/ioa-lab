"""Append each model attempt to its world's database. Never expose it as agent history."""

import asyncio
import json
import time
from contextlib import AsyncExitStack, asynccontextmanager

from transport import RateLimited

from . import observations, user_prompt
from .storage import backoff, dumps


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS model_calls(
          id INTEGER PRIMARY KEY, msg INTEGER NOT NULL, actor TEXT NOT NULL, task TEXT,
          attempt INTEGER NOT NULL, step INTEGER NOT NULL, adapter TEXT, model TEXT,
          started REAL, ended REAL, prompt TEXT, output TEXT, usage TEXT, result TEXT,
          status TEXT NOT NULL, error TEXT, turn INTEGER, UNIQUE(msg,attempt,step))""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(model_calls)")}
        for col in ("retry_delay", "retry_after", "cooldown_until"):
            if col not in columns:
                db.execute(f"ALTER TABLE model_calls ADD COLUMN {col} REAL")
        if "generation" not in columns:
            db.execute("ALTER TABLE model_calls ADD COLUMN generation TEXT")
        # Only an exclusive runner can reopen a world. An interrupted call is not a turn.
        db.execute("""UPDATE model_calls SET status='interrupted'
                      WHERE status IN ('started','returned') AND turn IS NULL""")


def resolve(db, msg, *, turn=None, error=None):
    db.execute(
        """UPDATE model_calls SET status=?,turn=?,error=?
           WHERE msg=? AND status='returned' AND turn IS NULL""",
        ("committed" if turn is not None else "rejected", turn, error, msg),
    )


def previous(world, view):
    """Recover completed tools and a safe error category for this exact inbox event."""
    if world is None:
        return [], None
    row = world.db.execute(
        """SELECT status,error,prompt,output,usage,result FROM model_calls
           WHERE msg=? AND actor=? ORDER BY attempt DESC,step DESC LIMIT 1""",
        (view["event"]["id"], view["name"]),
    ).fetchone()
    if not row or row["status"] not in ("error", "rejected", "paused"):
        return [], None
    # Use only the original tool transcript. Raw rejected prose, private notes and
    # any assistant-supplied error strings must never become system instructions.
    payload = json.loads(json.loads(row["prompt"])[-1]["content"])
    trace = payload.get("tool_history", [])
    if row["status"] == "paused":
        # The last completed tool is not yet included in its own input.
        from harness import parse

        trace.append(
            dict(
                action=parse(row["output"]),
                usage=json.loads(row["usage"]),
                result=json.loads(row["result"]),
            )
        )
        return trace, None
    if row["error"] == "JSONDecodeError":
        reason = "json"
    elif row["error"] == "ValueError":
        try:
            obj = json.loads(row["output"] or "")
        except ValueError:
            obj = None
        if not isinstance(obj, dict) or not all(
            isinstance(obj.get(key), str) and obj[key].strip() for key in ("to", "text")
        ):
            reason = "fields"
        elif "contextId" in obj and obj.get("to") in view["targets"]:
            reason = "context"
        else:
            reason = "target"
    else:
        reason = "runtime"
    return trace, reason


@asynccontextmanager
async def admission(world, view):
    # Only queue entry needs a separate write. Close the wait and open
    # inference atomically with the original call record.
    async with AsyncExitStack() as stack:
        wait_id = None
        if world.rate is not None:
            msg = view["event"]["id"]
            world.activity.phase(msg, "rpm_wait")
            async with world.write_lock:
                with world.db:
                    wait_id = observations.log(
                        world.db,
                        view["event"].get("task"),
                        msg,
                        view["name"],
                        "rpm_wait",
                    )
            try:
                await stack.enter_async_context(world.rate.admit(view["name"]))
            except (Exception, asyncio.CancelledError) as exc:
                async with world.write_lock:
                    with world.db:
                        observations.finish(world.db, wait_id, type(exc).__name__)
                raise
        yield wait_id


async def tool_started(world, view, capture, tool):
    if world is None:
        return
    msg = view["event"]["id"]
    async with world.write_lock:
        with world.db:
            observations.finish(world.db, capture["phase_id"])
            capture["phase_id"] = observations.log(
                world.db,
                view["event"].get("task"),
                msg,
                view["name"],
                "tool",
                name=tool,
                call_id=capture["call_id"],
            )
    world.activity.phase(msg, "tool", tool)


@asynccontextmanager
async def record(world, view, step, adapter, model, messages):
    """Persist input before dispatch and raw assistant text even on JSON errors."""
    capture = {}
    if world is None:
        yield capture
        return
    db = world.db
    msg = view["event"]["id"]
    async with admission(world, view) as wait_id, world.write_lock:
        # Take one model snapshot at admission, including retries and tool follow-ups.
        model = world.agents[view["name"]].get("model") or model
        capture["model"] = model
        generation = {}
        if world.catalog:
            profile = world.catalog.get(model)
            if not profile.enabled:
                raise ValueError("Model disabled")
            if profile.revision or world.catalog.defaults:
                capture["profile"] = profile
            generation = dict(revision=profile.revision, **profile.options())
        if adapter == "pi":
            generation.setdefault("max_tokens", 16384)
        if view.get("role") == "user":
            # Trace metadata only. Provider options come from the model profile.
            generation["user_prompt"] = user_prompt.VERSION
        with db:
            if wait_id is not None:
                observations.finish(db, wait_id)
            attempt = db.execute(
                "SELECT coalesce(max(attempt),0) FROM model_calls WHERE msg=?", (msg,)
            ).fetchone()[0] + int(step == 0)
            row = db.execute(
                """INSERT INTO model_calls(msg,actor,task,attempt,step,adapter,model,started,prompt,generation,status)
                   VALUES(?,?,?,?,?,?,?,?,?,?,'started')""",
                (
                    msg,
                    view["name"],
                    view["event"].get("task"),
                    attempt,
                    step,
                    adapter,
                    model,
                    time.time(),
                    dumps(messages),
                    dumps(generation),
                ),
            ).lastrowid
            capture["phase_id"] = observations.log(
                db, view["event"].get("task"), msg, view["name"], "infer", call_id=row
            )
    world.activity.phase(msg, "infer")
    error = None
    retry_delay = retry_after = until = None
    capture["call_id"] = row
    if msg in world.activity.live:
        world.activity.live[msg]["model"] = model
    try:
        yield capture
    except (Exception, asyncio.CancelledError) as exc:
        error = type(exc).__name__
        if isinstance(exc, RateLimited):
            retry_after = exc.retry_after
            _, retry_delay = backoff(db, msg, exc)
            until = exc.cooldown_until = time.time() + retry_delay
            if world.rate is not None:
                world.rate.defer(until)
        raise
    finally:
        ended = time.time()
        world.activity.phase(msg, "finishing")
        async with world.write_lock:
            with db:
                observations.finish(db, capture["phase_id"], error, ended)
                db.execute(
                    """UPDATE model_calls SET ended=?,output=?,usage=?,result=?,status=?,error=?,retry_delay=?,retry_after=?,cooldown_until=?
                       WHERE id=?""",
                    (
                        ended,
                        capture.get("output"),
                        dumps(capture.get("usage")),
                        dumps(capture.get("result")),
                        "error" if error else "returned",
                        error,
                        retry_delay,
                        retry_after,
                        until,
                        row,
                    ),
                )
                if error:
                    resolve(db, msg, error=error)
