"""Durable receiver state. Scheduling lanes and conversation scopes are independent."""

import json


def setup(db, ips, owners, queue_context):
    db.create_function("queue_context", 2, queue_context, deterministic=True)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS nodes(name TEXT PRIMARY KEY,ip TEXT UNIQUE NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions(actor TEXT,ip TEXT,through_seq INTEGER,summary TEXT,PRIMARY KEY(actor,ip));
    CREATE TABLE IF NOT EXISTS memories(actor TEXT,scope TEXT,seq INTEGER,body TEXT,PRIMARY KEY(actor,scope,seq));
    CREATE TABLE IF NOT EXISTS owner_archives(actor TEXT,seq INTEGER PRIMARY KEY,payload TEXT);
    CREATE INDEX IF NOT EXISTS reply_lookup ON inbox(reply) WHERE kind='reply';
    CREATE TABLE IF NOT EXISTS delegates(
      child INTEGER PRIMARY KEY,parent INTEGER NOT NULL,agent TEXT NOT NULL,peer TEXT NOT NULL,
      result INTEGER UNIQUE,closed INTEGER,queue_context TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS by_parent ON delegates(parent);
    CREATE TABLE IF NOT EXISTS consultations(
      request INTEGER PRIMARY KEY,task TEXT NOT NULL,agent TEXT NOT NULL,peer TEXT NOT NULL,
      question INTEGER UNIQUE NOT NULL,decision INTEGER UNIQUE,closed INTEGER);
    CREATE UNIQUE INDEX IF NOT EXISTS awaiting ON consultations(agent,peer) WHERE closed IS NULL;
    CREATE INDEX IF NOT EXISTS pending_consult ON consultations(task) WHERE closed IS NULL;
    """)
    with db:
        # Only the owner's assistant could invoke the old note tool. Archive
        # the table in the same transaction so a restart cannot import it twice.
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notes'"
        ).fetchone():
            db.execute("""
                INSERT INTO memories(actor,scope,seq,body)
                SELECT actor,'main',seq,body FROM notes WHERE 1
                ON CONFLICT(actor,scope,seq) DO UPDATE SET body =
                    excluded.body || char(10) || memories.body
                WHERE memories.body != excluded.body
            """)
            db.execute("ALTER TABLE notes RENAME TO legacy_notes")
        # Migrate pre-owner-channel databases without reassigning agent IPs.
        db.executemany("DELETE FROM nodes WHERE name=?", [(u,) for u in owners])
        if not db.execute("SELECT 1 FROM nodes").fetchone():
            db.executemany("INSERT INTO nodes VALUES(?,?)", ips.items())
        if dict(db.execute("SELECT name,ip FROM nodes")) != ips:
            raise ValueError("address map changed")
        if "channel" not in {r[1] for r in db.execute("PRAGMA table_info(inbox)")}:
            db.execute(
                "ALTER TABLE inbox ADD COLUMN channel TEXT NOT NULL DEFAULT 'main'"
            )
            db.execute(
                "UPDATE inbox SET channel=(SELECT ip FROM nodes WHERE name=inbox.src) WHERE kind='request'"
            )
        # exchange is the on-wire context. thread is local to the receiving
        # actor: a nested reply resumes the parent, never the child's session.
        columns = {r[1] for r in db.execute("PRAGMA table_info(inbox)")}
        for field in ("thread", "exchange", "sdk_id", "sdk_task"):
            if field not in columns:
                datatype = "BLOB" if field == "sdk_task" else "TEXT"
                db.execute(f"ALTER TABLE inbox ADD COLUMN {field} {datatype}")
        # Upgrade suspended calls in place. The original peer remains the
        # source address used for routing, permissions and reply delivery.
        if "queue_context" not in {
            r[1] for r in db.execute("PRAGMA table_info(delegates)")
        }:
            db.execute(
                "ALTER TABLE delegates ADD COLUMN queue_context TEXT NOT NULL DEFAULT ''"
            )
            db.execute("""
                UPDATE delegates SET queue_context=queue_context(agent,
                    (SELECT thread FROM inbox WHERE id=delegates.parent))
                WHERE closed IS NULL
            """)
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS delegating_lane
            ON delegates(agent,peer,queue_context) WHERE closed IS NULL
        """)
        db.execute("DROP INDEX IF EXISTS delegating")
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS sdk_requests ON inbox(sdk_id) WHERE kind='request'"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS thread_history ON inbox(dst,coalesce(thread,channel),processed)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS returned_contexts ON inbox(dst,coalesce(thread,channel),src,exchange,id) WHERE kind='reply'"
        )


def context(db, actor, ip, shared, config):
    state = db.execute(
        "SELECT through_seq,summary FROM sessions WHERE actor=? AND ip=?", (actor, ip)
    ).fetchone()
    through, summary = state or (0, "")
    rows = [
        dict(r)
        for r in db.execute(
            """SELECT t.seq,i.id,i.task,i.src,i.body,i.kind,i.reply,i.exchange AS contextId,t.action
    FROM inbox i JOIN turns t ON t.seq=i.processed WHERE i.dst=? AND coalesce(i.thread,i.channel)=? AND i.processed>? ORDER BY i.processed""",
            (actor, ip, through),
        )
    ]
    sizes = [len(json.dumps(r, ensure_ascii=False)) for r in rows]
    size = sum(sizes)
    limit = config.get("history_limit", 48)
    budget = config.get("session_chars", 16000)
    cut = 0
    while len(rows) - cut >= limit or size > budget:
        r = rows[cut]
        size -= sizes[cut]
        cut += 1
        through = r["seq"]
        answer = json.loads(r["action"])["text"]
        summary = (summary + f"\n#{through} 问 {r['body'][:80]} 答 {answer[:120]}")[
            -1200:
        ]

    def notes(scope):
        return [
            r[0]
            for r in db.execute(
                "SELECT body FROM memories WHERE actor=? AND scope=? ORDER BY seq DESC LIMIT 12",
                (actor, scope),
            )
        ][::-1]

    return dict(
        history=rows[cut:],
        session=dict(through_seq=through, summary=summary),
        private_memory=notes(ip),
        shared_memory=notes("*") if shared else None,
    )


def save(db, actor, ip, session, seq, action, shared):
    db.execute(
        "INSERT OR REPLACE INTO sessions VALUES(?,?,?,?)",
        (actor, ip, session["through_seq"], session["summary"]),
    )
    for key, scope in [("private_note", ip), ("shared_note", "*")]:
        if scope == "*" and not shared:
            continue
        text = action.get(key)
        text = text.strip()[:500] if isinstance(text, str) else ""
        if scope == "main" and action.get("to") == "note":
            note = action["text"].strip()
            text = note if not text or text == note else note + "\n" + text
        if text:
            db.execute(
                "INSERT INTO memories VALUES(?,?,?,?)",
                (actor, scope, seq, text),
            )
