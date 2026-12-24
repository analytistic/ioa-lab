"""An indexed event timeline, independent of prompts and agent memory."""

import time

MESSAGE_KINDS = ("request", "reply", "dialogue", "clarify", "owner_query", "decision")


def setup(db):
    with db:
        db.execute("BEGIN")
        first = not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='observations'"
        ).fetchone()
        db.execute("""CREATE TABLE IF NOT EXISTS observations(
            id INTEGER PRIMARY KEY, task TEXT, msg INTEGER, actor TEXT, peer TEXT,
            kind TEXT, name TEXT, started REAL, ended REAL, error TEXT, call_id INTEGER)""")
        db.execute(
            "CREATE TABLE IF NOT EXISTS final_report(id INTEGER PRIMARY KEY, data TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS default_model(id INTEGER PRIMARY KEY, name TEXT)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS task_events ON observations(task,id)")
        db.execute("CREATE INDEX IF NOT EXISTS actor_events ON observations(actor,id)")
        db.execute("CREATE INDEX IF NOT EXISTS msg_events ON observations(msg,kind)")
        db.execute("CREATE INDEX IF NOT EXISTS task_calls ON model_calls(task)")
        db.execute("CREATE INDEX IF NOT EXISTS task_owner ON tasks(owner)")
        if first:
            # Historical sends are real. Never invent historical phase boundaries.
            db.execute(
                """INSERT INTO observations(task,msg,actor,peer,kind,name,started,ended)
                       SELECT task,id,src,dst,'message',kind,created,NULL FROM inbox
                       WHERE kind IN (?,?,?,?,?,?) ORDER BY id""",
                MESSAGE_KINDS,
            )
        else:
            db.execute("""UPDATE observations SET error='Interrupted'
                        WHERE ended IS NULL AND error IS NULL AND kind!='message'""")


def log(
    db,
    task,
    msg,
    actor,
    kind,
    *,
    peer=None,
    name=None,
    call_id=None,
    started=None,
    instant=False,
    error=None,
):
    now = time.time()
    return db.execute(
        """INSERT INTO observations(task,msg,actor,peer,kind,name,call_id,started,ended,error)
              VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (
            task,
            msg,
            actor,
            peer,
            kind,
            name,
            call_id,
            started if started is not None else now,
            now if instant else None,
            error,
        ),
    ).lastrowid


def finish(db, row, error=None, at=None):
    db.execute(
        "UPDATE observations SET ended=?,error=? WHERE id=?",
        (at or time.time(), error, row),
    )
