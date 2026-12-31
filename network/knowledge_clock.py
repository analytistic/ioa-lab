"""Optional world calendar. Only the task publisher can advance this experiment's day."""

import re


def current(db):
    # Never create a clock, or infer a day from elapsed time, for older experiments.
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='knowledge_clock'"
    ).fetchone():
        return None
    row = db.execute("SELECT digest, day FROM knowledge_clock WHERE id=1").fetchone()
    return {"digest": row[0], "day": row[1]} if row else None


def publish(db, digest, day):
    """Run in the same transaction as task publication, never on a UI request."""
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or type(day) is not int or day < 1:
        raise ValueError("Expected a graph digest and positive world day")
    db.execute(
        "CREATE TABLE IF NOT EXISTS knowledge_clock ("
        "id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL, day INTEGER NOT NULL)"
    )
    updated = db.execute(
        "INSERT INTO knowledge_clock VALUES (1,?,?) ON CONFLICT(id) DO UPDATE "
        "SET day=excluded.day WHERE digest=excluded.digest AND day<=excluded.day",
        (digest, day),
    )
    if updated.rowcount != 1:
        raise ValueError("Cannot change the graph or rewind a published experiment")
