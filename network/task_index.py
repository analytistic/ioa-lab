"""Scope A2A reads to the caller's local conversation before filtering or paging."""

import time

from a2a.types.a2a_pb2 import ListTasksResponse, Task
from a2a.utils.errors import InvalidParamsError, TaskNotFoundError
from a2a.utils.task import (
    ListTasksCursor,
    apply_history_length,
    decode_list_tasks_cursor,
    encode_list_tasks_cursor,
    validate_history_length,
    validate_page_size,
)

VISIBLE = "kind='request' AND sdk_id IS NOT NULL AND src=? AND dst=? AND sdk_scope=?"


def caller_scope(db, caller, root, parent):
    if parent is None:
        return "main"
    row = db.execute(
        "SELECT coalesce(thread,channel) FROM inbox WHERE id=? AND dst=? AND task=?",
        (parent, caller, root),
    ).fetchone()
    if not row or not row[0]:
        raise ValueError("Missing caller context")
    return row[0]


def setup(db):
    with db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(inbox)")}
        for key, kind in (
            ("sdk_scope", "TEXT"),
            ("sdk_state", "INTEGER"),
            ("sdk_updated", "INTEGER"),
        ):
            if key not in columns:
                db.execute(f"ALTER TABLE inbox ADD COLUMN {key} {kind}")
        # Older SDK tasks lacked timestamps. Use the recorded reply time if available.
        for row in db.execute("""SELECT q.id,q.sdk_task,q.src,q.task,q.reply,coalesce(r.created,q.created)
          FROM inbox q LEFT JOIN inbox r ON r.reply=q.id AND r.kind='reply'
          WHERE q.kind='request' AND q.sdk_task IS NOT NULL AND q.sdk_updated IS NULL"""):
            job = Task.FromString(row[1])
            if not job.status.HasField("timestamp"):
                job.status.timestamp.FromNanoseconds(int(row[5] * 1_000_000_000))
            scope = caller_scope(db, row[2], row[3], row[4])
            db.execute(
                "UPDATE inbox SET sdk_scope=?,sdk_state=?,sdk_updated=?,sdk_task=? WHERE id=?",
                (
                    scope,
                    job.status.state,
                    job.status.timestamp.ToNanoseconds(),
                    job.SerializeToString(),
                    row[0],
                ),
            )
        db.execute("""CREATE INDEX IF NOT EXISTS sdk_listing ON inbox(src,dst,sdk_scope,sdk_updated DESC,sdk_id DESC)
                      WHERE kind='request' AND sdk_id IS NOT NULL""")


def update(db, request, job, state):
    job.status.state = state
    job.status.timestamp.FromNanoseconds(time.time_ns())
    db.execute(
        "UPDATE inbox SET sdk_task=?,sdk_updated=?,sdk_state=? WHERE id=?",
        (job.SerializeToString(), job.status.timestamp.ToNanoseconds(), state, request),
    )


def load(db, key, caller, receiver, scope="main"):
    row = db.execute(
        f"SELECT sdk_task FROM inbox WHERE {VISIBLE} AND sdk_id=?",
        (caller, receiver, scope, key),
    ).fetchone()
    if not row:
        raise TaskNotFoundError()
    return Task.FromString(row[0])


def list_tasks(db, params, caller, receiver, scope):
    validate_history_length(params)
    size = params.page_size if params.HasField("page_size") else 50
    validate_page_size(size)
    where = VISIBLE
    args = [caller, receiver, scope]
    if params.context_id:
        where += " AND exchange=?"
        args.append(params.context_id)
    if params.status:
        where += " AND sdk_state=?"
        args.append(params.status)
    if params.HasField("status_timestamp_after"):
        where += " AND sdk_updated>=?"
        args.append(
            min(2**63 - 1, max(0, params.status_timestamp_after.ToNanoseconds()))
        )
    total = db.execute(f"SELECT count(*) FROM inbox WHERE {where}", args).fetchone()[0]
    if params.page_token:
        cursor = decode_list_tasks_cursor(params.page_token)
        if (
            cursor is None
            or cursor.timestamp_ns is None
            or not 0 <= cursor.timestamp_ns < 2**63
        ):
            raise InvalidParamsError("Invalid pageToken")
        where += " AND (sdk_updated,sdk_id)<(?,?)"
        args.extend([cursor.timestamp_ns, cursor.task_id])
    rows = db.execute(
        f"""SELECT sdk_task FROM inbox WHERE {where}
                        ORDER BY sdk_updated DESC,sdk_id DESC LIMIT ?""",
        [*args, size + 1],
    ).fetchall()
    result = ListTasksResponse(total_size=total, page_size=size)
    for row in rows[:size]:
        task = Task.FromString(row[0])
        if not params.include_artifacts:
            task.ClearField("artifacts")
        result.tasks.append(apply_history_length(task, params))
    if len(rows) > size:
        last = result.tasks[-1]
        result.next_page_token = encode_list_tasks_cursor(
            ListTasksCursor(last.status.timestamp.ToNanoseconds(), last.id)
        )
    return result
