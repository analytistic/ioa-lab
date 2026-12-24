"""SQLite lifecycle, exclusive runner ownership and experiment snapshots."""

import fcntl
import json
import random
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from transport import RateLimited


class WorldBusy(RuntimeError):
    """Another runner holds the database lock."""


def dumps(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def connect(stack, path, create):
    if path is None:
        db = stack.enter_context(closing(sqlite3.connect(":memory:")))
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA temp_store=MEMORY")
        return db
    path.parent.mkdir(parents=True, exist_ok=True)
    if create:
        path.touch(mode=0o600, exist_ok=False)
    elif not path.is_file():
        raise FileNotFoundError(path)
    lock = stack.enter_context(Path(str(path) + ".runner.lock").open("ab"))
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise WorldBusy("This world already has a runner") from exc
    db = stack.enter_context(closing(sqlite3.connect(path)))
    # Allow read-only history queries alongside the runner; retain durable commits.
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.row_factory = sqlite3.Row
    return db


def initialize(db, config, visibility, mode, backend):
    db.executescript("""
    CREATE TABLE settings(config,visibility,mode,backend);
    CREATE TABLE tasks(id TEXT PRIMARY KEY,owner TEXT,request TEXT,finished INTEGER DEFAULT 0,opened REAL,closed REAL);
    CREATE TABLE agenda(owner TEXT PRIMARY KEY,position INTEGER,next_at REAL);
    CREATE TABLE incoming(id INTEGER PRIMARY KEY,owner TEXT,request TEXT);
    CREATE TABLE failures(msg INTEGER PRIMARY KEY,attempts INTEGER,retry REAL,error TEXT);
    CREATE TABLE inbox(id INTEGER PRIMARY KEY,task TEXT,src TEXT,dst TEXT,body TEXT,kind TEXT,reply INTEGER,created REAL,processed INTEGER);
    CREATE INDEX waiting ON inbox(dst,id) WHERE processed IS NULL;
    CREATE INDEX bytask ON inbox(task,processed,kind);
    CREATE INDEX byowner ON tasks(owner,finished);
    CREATE TABLE turns(seq INTEGER PRIMARY KEY,msg INTEGER UNIQUE,actor TEXT,task TEXT,owner TEXT,tick INTEGER,inputs TEXT,action TEXT,usage TEXT,completed REAL);
    CREATE INDEX actor_history ON turns(actor,owner,seq);
    """)
    with db:
        db.execute(
            "INSERT INTO settings VALUES(?,?,?,?)",
            (dumps(config), visibility, mode, backend),
        )


def settings(db):
    raw, visibility, mode, backend = db.execute("SELECT * FROM settings").fetchone()
    return json.loads(raw), visibility, mode, backend


def saved_ips(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='nodes'").fetchone():
        return {}
    return dict(db.execute("SELECT name,ip FROM nodes"))


def snapshot(db, path):
    path = Path(path)
    path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path)) as dst:
        db.backup(dst)


def backoff(db, msg, err):
    prev = db.execute("SELECT attempts FROM failures WHERE msg=?", (msg,)).fetchone()
    n = prev[0] + 1 if prev else 1
    base = min(300, 2 ** min(n, 9))
    # Positive jitter never shortens a provider-requested minimum.
    delay = max(base, getattr(err, "retry_after", None) or 0) + random.uniform(
        0, min(5, base * 0.2)
    )
    return n, delay


def record_failure(db, msg, err):
    with db:
        n, delay = backoff(db, msg, err)
        retry = time.time() + delay
        if isinstance(err, RateLimited) and hasattr(err, "cooldown_until"):
            retry = err.cooldown_until
        db.execute(
            "INSERT OR REPLACE INTO failures VALUES(?,?,?,?)",
            (
                msg,
                n,
                retry,
                type(err).__name__,
            ),
        )
