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
        if "key_slot" not in columns:
            db.execute("ALTER TABLE model_calls ADD COLUMN key_slot TEXT")
        if "generation" not in columns:
            db.execute("ALTER TABLE model_calls ADD COLUMN generation TEXT")
        # Only an exclusive runner can reopen a world. An interrupted call is not a turn.
        db.execute("""UPDATE model_calls SET status='interrupted'
                      WHERE status IN ('started','returned','reviewed') AND turn IS NULL""")


def resolve(db, msg, *, turn=None, error=None):
    db.execute(
        """UPDATE model_calls SET status=?,turn=?,error=?
           WHERE msg=? AND turn IS NULL AND
             (status='returned' OR (status='decided' AND ? IS NOT NULL))""",
        ("committed" if turn is not None else "rejected", turn, error, msg, turn),
    )


def pending_done(world, view):
    """Archive retries must never ask the user to make a second decision."""
    row = world.db.execute(
        """SELECT output,usage FROM model_calls WHERE msg=? AND actor=? AND task=?
           AND status='decided' AND turn IS NULL""",
        (view["event"]["id"], view["name"], view["event"]["task"]),
    ).fetchone()
    if row:
        from harness import parse

        return parse(row["output"]), json.loads(row["usage"])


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
            {
                "action": parse(row["output"]),
                "usage": json.loads(row["usage"]),
                "result": json.loads(row["result"]),
            }
        )
        return trace, None
    if row["error"] == "AttachmentError":
        reason = "file"
    elif row["error"] == "JSONDecodeError":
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
async def admission(world, view, flight=None):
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
            await stack.enter_async_context(world.operations.reserve(view, flight))
        except (Exception, asyncio.CancelledError) as exc:
            if wait_id is not None:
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
async def record(world, view, step, adapter, model, messages, *, flight=None):
    """Persist input before dispatch and raw assistant text even on JSON errors."""
    capture = {}
    if world is None:
        yield capture
        return
    db = world.db
    msg = view["event"]["id"]
    async with admission(world, view, flight) as wait_id, world.write_lock:
        # Take one model snapshot at admission, including retries and tool follow-ups.
        model = world.agents[view["name"]].get("model") or model
        capture["model"] = model
        generation = {}
        slot = ""
        if world.catalog:
            delay, slot = world.catalog.pool.choose(model, time.time())
            if delay:
                # A live model edit raced admission. Return the operation to
                # the existing inbox without ever sending an over-budget call.
                from .admission import DispatchStopped

                with db:
                    if wait_id is not None:
                        observations.finish(db, wait_id)
                raise DispatchStopped
            profile = world.catalog.get(model, slot)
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
            if view.get("user_stage"):
                generation["user_stage"] = view["user_stage"]
        with db:
            if wait_id is not None:
                observations.finish(db, wait_id)
            last = db.execute(
                "SELECT attempt,step FROM model_calls WHERE msg=? ORDER BY attempt DESC,step DESC LIMIT 1",
                (msg,),
            ).fetchone()
            attempt = last[0] + int(step <= last[1]) if last else 1
            started = time.time()
            row = db.execute(
                """INSERT INTO model_calls(msg,actor,task,attempt,step,adapter,model,started,prompt,generation,key_slot,status)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,'started')""",
                (
                    msg,
                    view["name"],
                    view["event"].get("task"),
                    attempt,
                    step,
                    adapter,
                    model,
                    started,
                    dumps(messages),
                    dumps(generation),
                    slot or None,
                ),
            ).lastrowid
            capture["phase_id"] = observations.log(
                db, view["event"].get("task"), msg, view["name"], "infer", call_id=row
            )
        if world.rate is not None:
            world.rate.record(started)
        if world.catalog:
            world.catalog.pool.record(model, slot, started)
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
            if world.catalog:
                world.catalog.pool.defer(model, slot, time.time(), until)
            if world.rate is not None:
                if slot:
                    world.rate.queue.wake()
                else:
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
                        "error"
                        if error
                        else "decided"
                        if capture.get("decided")
                        else "returned",
                        error,
                        retry_delay,
                        retry_after,
                        until,
                        row,
                    ),
                )
                if error:
                    resolve(db, msg, error=error)
