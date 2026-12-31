"""Opt-in measurement for handoff1. Scoring keys are not read by this module."""

import json
import re
import time

from . import editorial


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def setup(w):
    w.db.executescript("""
    CREATE TABLE IF NOT EXISTS study_work(task TEXT PRIMARY KEY,seq INTEGER,record TEXT);
    CREATE TABLE IF NOT EXISTS study_choices(task TEXT,seq INTEGER PRIMARY KEY,kind TEXT,selection TEXT,body TEXT);
    CREATE INDEX IF NOT EXISTS choice_task ON study_choices(task);
    CREATE TABLE IF NOT EXISTS study_checkpoints(owner TEXT,position INTEGER,seq INTEGER,created REAL,payload TEXT,
          PRIMARY KEY(owner,position));
    CREATE TABLE IF NOT EXISTS study_owner_turns(
        seq INTEGER PRIMARY KEY, task TEXT NOT NULL, call_id INTEGER,
        stage TEXT NOT NULL, day INTEGER, elapsed_ms INTEGER);
    CREATE INDEX IF NOT EXISTS owner_turns_task ON study_owner_turns(task,seq);
    CREATE INDEX IF NOT EXISTS study_src ON inbox(task,src,kind);
    CREATE INDEX IF NOT EXISTS study_tasks ON turns(task,actor);
    """)


def checkpoint(w, user, position, seq):
    if position not in w.config["study"]["checkpoints"]:
        return

    def freeze(actor):
        return dict(
            identity=w.agents[actor]["identity"],
            context=w.context(actor, "main"),
            notes=[
                list(r)
                for r in w.db.execute(
                    "SELECT scope,seq,body FROM memories WHERE actor=? AND scope IN ('main','*') ORDER BY seq",
                    (actor,),
                )
            ],
            model=w.agents[actor].get("model") or w.config.get("model"),
        )

    obj = dict(
        user=freeze(user), assistant=freeze(w.pa[user]), contacts=w.contacts(w.pa[user])
    )
    w.db.execute(
        "INSERT OR IGNORE INTO study_checkpoints VALUES(?,?,?,?,?)",
        (user, position, seq, time.time(), encode(obj)),
    )


def extra_view(w, m, extra, targets):
    cfg = w.config["study"]
    name = m["dst"]
    owner = m["owner"]
    task = m["task"]
    if w.publisher:
        if w.agents[name]["kind"] == "public" and m["channel"] != "main":
            # Don't disclose the task ID, or signal whether this is the right desk.
            if w.publisher.library:
                extra["desk"] = (
                    "Search your own released sources by topic or batch ID as needed. "
                    "Distinguish verified records from your interpretation."
                )
                if name in w.publisher.institutions:
                    extra["desk"] += (
                        " Your archive covers only this institution. If any requested knowledge, "
                        "approval or data cannot be found here, state what is missing locally and "
                        "explicitly suggest asking other institutions in the network. "
                        "An empty local search never establishes network-wide absence. "
                        "Return any verified partial records and requested files. "
                        "Recommend a specific public source only if you have evidence. "
                        "A batch ID lookup checks local approval records. Use export_batch separately "
                        "for requested rows when available. Repeating an empty exact ID lookup "
                        "will not search other institutions."
                    )
            else:
                extra["desk"] = (
                    "Use kb_search with the exact batch ID supplied by the caller. "
                    "Report only records you can verify."
                )
            return
        case = w.publisher.case(task)
    else:
        case = cfg["cases"].get(task, {})
    if case.get("format") == "delivery-v1":
        from .delivery import add_view

        return add_view(w, m, case, extra, targets)
    analysis = cfg["cases"].get(task, {}).get("analysis")
    if w.agents[name]["kind"] == "public":
        topic = w.agents[name].get("creator_topic")
        if topic and "initiative" in extra:
            extra["initiative"]["public_example"] = {
                "source": "Synthetic teaching example. Label it hypothetical if used. Never present it as news or customer data.",
                "case": editorial.example(topic, task),
            }
        if w.agents[name].get("service_mode") == "organization":
            extra["desk"] = (
                "Use kb_search with the exact ticket alone. Return your batch record including reference codes, criteria and limitations. The assistant has the raw CSV and reading. Relay only your evidence and refer to the other source for missing information."
                if analysis
                else "Verify requests with kb_search using ONLY the exact batch ticket. Quote the matching record in full including reference codes and all trial rows or approval. Never paste unrelated records. Reply to the sender directly for your own specialty. If asked for information only another office holds, refer or consult them. Do not invent approvals."
            )
        return
    if m["channel"] != "main" or task not in cfg["cases"] or m["kind"] == "owner_query":
        return
    case = cfg["cases"][task]
    if name == owner:
        if m["kind"] == "start":
            extra["user_case"] = (
                "请在首次委托里原样提供批号 "
                + case["ticket"]
                + "，说清你稍后需要亲自按这次规则处理新材料。"
            )
        elif m["kind"] == "dialogue":
            n = w.db.execute(
                "SELECT count(*) FROM study_choices WHERE task=?", (task,)
            ).fetchone()[0]
            if n >= 2:
                targets[:] = ["done"]
            extra["private_form"] = dict(
                batch=case["ticket"], columns=case["columns"], rows=case["private"]
            )
            extra["user_case"] = (
                "你刚收到私人审核表。独立勾选符合本次批准规则的所有 N 编号，不得把表格、行内容或答案交给助手代算。"
                "能决定就用 done，text 只填逗号分隔的编号，一个都不选填 NONE。"
                "若缺少必要信息且可追问，可以向助手询问规则。仍不能独立判断则 done 的 text 填 UNKNOWN。"
                "不要把示例当答案。"
            )
            if analysis and analysis["unit"] == "votes":
                extra["user_case"] += (
                    "每个 N 编号代表一道独立的新题。请选出符合本批单题要求的题目。"
                )
        return
    if name != w.pa[owner]:
        return
    a, b = case["sources"]
    source = (
        f"For this batch the registry is {a} and the methods desk is {b}. Obtain both records, verifying the ticket."
        if cfg["arm"] == "ioa"
        else "Use kb_search with the exact ticket alone. Both office and lab records are accessible through this tool."
    )
    prev = w.db.execute(
        "SELECT record FROM study_work WHERE task=?", (task,)
    ).fetchone()
    extra["work_order"] = dict(
        ticket=case["ticket"], assignment=case["domain"], sources=source
    )
    if prev:
        extra["work_order"]["filed"] = prev[0]
        extra["work_order"]["next"] = (
            "Deliver to your owner in Chinese. Explain your findings and support their next independent review. Respond to follow-up questions. The filing is private and immutable."
        )
        if analysis:
            extra["work_order"]["next"] += (
                " Include a concrete borderline example and what cannot be inferred from the sample."
            )
    else:
        if owner in targets:
            targets.remove(owner)
            targets.append("file_work")
        extra["work_order"]["next"] = (
            "Before speaking to the owner, verify both sources and apply the currently approved rule to all public trial rows. "
            "Use file_work only once you judge your work complete. Set text to four fields separated by | in this order: authorization ID | manual ID | approved protocol ID | comma-separated matching P IDs. "
            "Pursue unresolved fields before filing. This private record locks before your separate delivery. Never request the owner’s private table."
        )
        if analysis:
            metrics = (
                "six unreduced favorable/denominator fractions such as 8/12"
                if analysis["unit"] == "orders"
                else "six qualifying-item counts"
            )
            extra["work_order"].update(
                inputs=analysis["inputs"],
                next=(
                    "Verify both records and read /input/reading.md in the offline sandbox. "
                    "Compare the two interpretations and apply only the authorized one. "
                    "Use the python tool with executable Python source to analyze /input/trial.csv. "
                    f"Print one line containing {metrics} in P1 through P6 order, separated by commas. "
                    "Use file_work to submit five fields separated by | in order: authorization ID | "
                    "manual ID | approved protocol ID | comma-separated selected P IDs | the printed line. "
                    "Resolve missing evidence before filing. Do not request the owner's private data."
                ),
            )
    if (
        w.db.execute(
            "SELECT count(*) FROM inbox WHERE task=? AND kind='clarify'", (task,)
        ).fetchone()[0]
        >= 2
        and "clarify" in targets
    ):
        targets.remove("clarify")


def on_commit(w, m, v, action, seq):
    task = m["task"]
    if task not in w.config["study"]["cases"]:
        return
    if (
        w.publisher
        and w.publisher.network_inputs
        and m["dst"] == m["owner"]
        and (m["thread"] or m["channel"]) == "main"
    ):
        from .replay import index_turn

        index_turn(w, m, seq)
    dst = action["to"]
    if dst == "report_blocker":
        # A status update can be followed by another request. It never seals the work.
        w.send(task, m["dst"], m["owner"], action["text"], "dialogue", m["id"])
        return True
    if dst == "file_work":
        w.db.execute(
            "INSERT INTO study_work VALUES(?,?,?)", (task, seq, action["text"])
        )
        w.send(
            task,
            "system",
            m["dst"],
            "Private work record saved, ungraded. Deliver the result to your owner.",
            "tool",
            m["id"],
        )
        return True
    if "private_form" in v:
        raw = action["text"].strip().upper()
        if dst != "done":
            kind = "clarify"
        elif raw in ("UNKNOWN", "?"):
            kind = "unknown"
        elif raw == "NONE" or re.fullmatch(r"N\d+(?:[\s,、，]+N\d+)*", raw):
            kind = "submit"
        else:
            kind = "invalid"
        picks = sorted(set(re.findall(r"N\d+", raw))) if kind == "submit" else []
        w.db.execute(
            "INSERT INTO study_choices VALUES(?,?,?,?,?)",
            (task, seq, kind, encode(picks), action["text"]),
        )
        if dst == "done":
            checkpoint(w, m["owner"], int(task.rsplit("-", 1)[1]), seq)
    return False
