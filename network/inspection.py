"""Read-only, paged projections for the operator. Never used in an agent view."""

import json
import math
import time
from collections import defaultdict

from . import address_book, social
from .routing import identifiers

PAGE = 40


def page(rows):
    items = [dict(r) for r in rows]
    return dict(items=items[:PAGE], more=len(items) > PAGE)


def tasks(db, params):
    before = int(params.get("cursor") or 0)
    owner = params.get("owner", "")
    q = params.get("q", "").strip()[:140]
    return page(
        db.execute(
            """
        SELECT rowid AS cursor,id,owner,request,opened,closed,finished,
             (SELECT name FROM observations WHERE task=t.id AND kind='done' AND actor=t.owner) AS outcome,
             (SELECT count(*) FROM observations WHERE task=t.id AND kind='message') AS messages,
             (SELECT count(*) FROM model_calls WHERE task=t.id) AS calls
        FROM tasks t
        WHERE (?=0 OR rowid<?) AND (?='' OR owner=?)
          AND (instr(lower(id),lower(?)) OR instr(lower(request),lower(?)))
        ORDER BY rowid DESC LIMIT ?""",
            (before, before, owner, owner, q, q, PAGE + 1),
        )
    )


def events(db, params):
    # Whole-network feed is newest first, one task reads in chronological order.
    task = params.get("task", "")
    filters = []
    values = []
    for param, field in [("task", "e.task"), ("owner", "t.owner"), ("phase", "e.kind")]:
        if params.get(param):
            filters.append(field + "=?")
            values.append(params[param])
    if params.get("actor"):
        filters.append("(e.actor=? OR e.peer=?)")
        values.extend([params["actor"]] * 2)
    if params.get("cursor"):
        filters.append("e.id>?" if task else "e.id<?")
        values.append(int(params["cursor"]))
    order = "ASC" if task else "DESC"
    where = " AND ".join(filters) or "1"
    result = page(
        db.execute(
            f"""
        SELECT e.*,e.id AS cursor,t.owner,t.closed,c.model,c.attempt,c.retry_delay,c.retry_after,
               CASE WHEN e.kind='message' THEN substr(i.body,1,128) END AS preview
        FROM observations e LEFT JOIN tasks t ON e.task=t.id
        LEFT JOIN model_calls c ON c.id=e.call_id
        LEFT JOIN inbox i ON i.id=e.msg
        WHERE {where} ORDER BY e.id {order} LIMIT ?""",
            (*values, PAGE + 1),
        )
    )
    if task:
        row = db.execute(
            "SELECT id,request,owner,opened,closed FROM tasks WHERE id=?", (task,)
        ).fetchone()
        if not row:
            raise ValueError("Unknown task")
        result["task"] = dict(row)
    return result


def event_detail(db, params):
    e = db.execute(
        "SELECT * FROM observations WHERE id=?", (int(params["id"]),)
    ).fetchone()
    if not e:
        raise ValueError("Unknown event")
    item = dict(e)
    kind = e["kind"]
    if kind == "message":
        m = db.execute("SELECT * FROM inbox WHERE id=?", (e["msg"],)).fetchone()
        item.update(text=m["body"], reply=m["reply"], **identifiers(m))
    elif e["call_id"]:
        c = db.execute(
            """SELECT model,adapter,step,attempt,status,usage,output,result,generation,
                      retry_delay,retry_after FROM model_calls WHERE id=?""",
            (e["call_id"],),
        ).fetchone()
        if c:
            item.update(
                model=c["model"],
                generation=json.loads(c["generation"] or "{}"),
                adapter=c["adapter"],
                step=c["step"],
                attempt=c["attempt"],
                status=c["status"],
                usage=json.loads(c["usage"] or "null"),
                retry_delay=c["retry_delay"],
                retry_after=c["retry_after"],
            )
            if kind == "tool":
                from harness import parse

                try:
                    item["input"] = parse(c["output"])["text"]
                except (TypeError, AttributeError, ValueError):
                    pass
                item["result"] = json.loads(c["result"] or "null")
    elif kind == "tool" and e["name"] in address_book.TOOLS:
        item.update(address_book.event_detail(db,e["id"]))
    elif kind == "tool" and e["name"] in social.TOOLS:
        action = db.execute(
            "SELECT input,result FROM social_actions WHERE event=?", (e["id"],)
        ).fetchone()
        if action:
            item.update(input=action["input"], result=json.loads(action["result"]))
    elif kind in ("tool", "done"):
        turn = db.execute(
            "SELECT action FROM turns WHERE msg=?", (e["msg"],)
        ).fetchone()
        if turn:
            action = json.loads(turn[0])
            if kind == "done":
                item["text"] = action["text"]
            else:
                item["input"] = action["text"]
                row = db.execute(
                    "SELECT body FROM inbox WHERE reply=? AND kind='tool'", (e["msg"],)
                ).fetchone()
                if row:
                    item["result"] = row[0]
    return item


def latency(samples):
    values = sorted(samples)

    def percentile(p):
        return round(values[math.ceil(len(values) * p) - 1] * 1000) if values else None

    return dict(count=len(values), p50_ms=percentile(0.50), p95_ms=percentile(0.95))


def report(db):
    phases = defaultdict(list)
    tools = defaultdict(list)
    actors = defaultdict(lambda: dict(calls=0, tools=0, errors=0, limited=0))
    for kind, name, actor, start, end, error in db.execute(
        """SELECT kind,name,actor,started,ended,error FROM observations
            WHERE kind IN ('message','rpm_wait','tool','infer')"""
    ):
        if kind == "tool":
            actors[actor]["tools"] += 1
        if end is None or error in ("DispatchStopped", "CancelledError", "Interrupted"):
            continue
        duration = max(0, end - start)
        phases[kind].append(duration)
        if kind == "tool":
            tools[name].append(duration)
    tokens = known = calls = errors = limited = 0
    for actor, usage, error, status in db.execute(
        "SELECT actor,usage,error,status FROM model_calls"
    ):
        calls += 1
        actors[actor]["calls"] += 1
        if status in ("error", "rejected", "interrupted"):
            errors += 1
            actors[actor]["errors"] += 1
        if error == "RateLimited":
            limited += 1
            actors[actor]["limited"] += 1
        u = json.loads(usage or "null") or {}
        if not isinstance(u, dict):
            continue
        total = u.get("total_tokens", u.get("totalTokens"))
        if isinstance(total, (int, float)) and total > 0:
            tokens += total
            known += 1
    owners = [
        dict(r)
        for r in db.execute("""SELECT owner,count(finished) AS total, count(*) - count(finished) AS excluded,
            coalesce(sum(finished), 0) AS completed FROM tasks GROUP BY owner""")
    ]
    return dict(
        generated=time.time(),
        owners=owners,
        user_outcomes=dict(db.execute("""
            SELECT e.name,count(*) FROM observations e JOIN tasks t ON t.id=e.task
            WHERE e.kind='done' AND e.name IS NOT NULL AND e.actor=t.owner
              AND t.finished=1 GROUP BY e.name
        """)),
        user_prompt_versions=[
            dict(r) for r in db.execute("""
                SELECT json_extract(generation,'$.user_prompt') AS version,
                       min(id) AS first_call, min(started) AS first_use, count(*) AS calls
                FROM model_calls WHERE json_extract(generation,'$.user_prompt') IS NOT NULL
                GROUP BY version ORDER BY first_call
            """)
        ],
        actors=dict(actors),
        calls=calls,
        tokens=tokens if known else None,
        usage_calls=known,
        errors=errors,
        limited=limited,
        messages=db.execute(
            "SELECT count(*) FROM observations WHERE kind='message'"
        ).fetchone()[0],
        phases={k: latency(v) for k, v in phases.items()},
        tools={k: latency(v) for k, v in tools.items()},
        mixed_tasks=[
            dict(row)
            for row in db.execute("""SELECT task,actor,group_concat(DISTINCT model) AS models FROM model_calls
                WHERE task IS NOT NULL GROUP BY task,actor HAVING count(DISTINCT model)>1""")
        ],
        models=[
            dict(r)
            for r in db.execute("""SELECT model,adapter,count(*) AS calls
                        FROM model_calls GROUP BY model,adapter""")
        ],
        model_changes=[
            dict(r)
            for r in db.execute(
                "SELECT actor,name AS model,started FROM observations WHERE kind='model' ORDER BY id"
            )
        ],
        note="完成数来自任务结束记录，未判定任务正确性和用户理解。消息耗时统计从发送到首次接手。",
    )


def read(db, params):
    return {
        "tasks": tasks,
        "events": events,
        "event": event_detail,
    }[params["kind"]](db, params)
