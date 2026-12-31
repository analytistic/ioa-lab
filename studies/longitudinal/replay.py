"""Read exact, time-bounded owner evidence. No model calls or scoring keys."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from network.owner_journal import conversation


def index_turn(world, message, seq):
    """Commit a pointer, not a second copy of the model prompt."""
    db, pub = world.db, world.publisher
    task = message["task"]
    kind = message["kind"]
    stage = kind
    if kind == "dialogue":
        filed = db.execute("SELECT 1 FROM study_work WHERE task=?", (task,)).fetchone()
        if not filed:
            stage = "blocker"
        elif db.execute(
            "SELECT 1 FROM study_owner_turns WHERE task=? AND stage='delivery'", (task,)
        ).fetchone():
            stage = "followup"
        else:
            stage = "delivery"
    db.execute(
        """
        INSERT INTO study_owner_turns(seq,task,call_id,stage,day,elapsed_ms)
        VALUES(?,?,(SELECT id FROM model_calls WHERE msg=? AND turn=? AND actor=?
            AND status='committed' AND step=0 ORDER BY id DESC LIMIT 1),?,?,?)
    """,
        (seq, task, message["id"], seq, message["owner"], stage, pub.day, pub.elapsed),
    )


def snapshots(db, task):
    """Separate the received message, owner's reaction and any subsequent archive."""
    pa = None
    for (
        seq,
        stage,
        day,
        ms,
        msg,
        owner,
        actor,
        action,
        source,
        prompt,
        archive,
    ) in db.execute(
        """
        SELECT o.seq,o.stage,o.day,o.elapsed_ms,t.msg,t.owner,t.actor,t.action,
               i.src,c.prompt,a.payload
        FROM study_owner_turns o JOIN turns t ON t.seq=o.seq AND o.task=t.task
        JOIN inbox i ON t.msg=i.id AND i.processed=t.seq
        LEFT JOIN model_calls c ON c.id=o.call_id AND c.turn=o.seq AND c.actor=t.actor
             AND c.msg=t.msg AND c.task=t.task AND c.status='committed' AND c.step=0
        LEFT JOIN owner_archives a ON a.seq=t.seq AND a.actor=t.actor
        WHERE o.task=? ORDER BY o.seq
    """,
        (task,),
    ):
        if not prompt:
            raise ValueError(f"Missing user decision call at turn {seq}")
        view = json.loads(json.loads(prompt)[-1]["content"])
        if (
            actor != owner
            or view["name"] != owner
            or view["role"] != "user"
            or view["event"]["id"] != msg
            or view["event"]["task"] != task
        ):
            raise ValueError("Mismatched owner snapshot")
        decision = json.loads(action)
        if stage == "start":
            pa = decision["to"]
        if not pa or source not in ("system", pa):
            raise ValueError("Missing delegation or unexpected sender")
        yield {
            "seq": seq,
            "stage": stage,
            "day": day,
            "elapsed_ms": ms,
            "before_reply": view,
            "after_reply": conversation(db, owner, pa, task, through=seq),
            "archive": json.loads(archive) if archive else None,
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("db", type=Path)
    p.add_argument("task")
    args = p.parse_args()
    with closing(
        sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        for snapshot in snapshots(db, args.task):
            print(json.dumps(snapshot, ensure_ascii=False))
