"""Read-only rolling evaluation. Keep incomplete tasks separate from failed answers."""

import argparse
import csv
import json
import os
import re
import sqlite3
from collections import Counter
from pathlib import Path

from .build import ROOT
from .concepts import mentions


def judge(record, case):
    if not record:
        return None
    items = [s.strip().upper() for s in record.split("|")]
    evidence, method, code, sample = case["work"]
    if len(items) != (5 if "analysis" in case else 4):
        return "format"
    if items[:3] != [evidence, method, code]:
        return "reference"
    if not re.fullmatch(r"P\d+(?:[\s,，、]+P\d+)*", items[3]):
        return "format"
    if set(re.findall(r"P\d+", items[3])) != set(sample):
        return "trial"
    if "analysis" in case and metrics(items[4]) != case["metrics"]:
        return "metrics"
    return "ok"


def metrics(line):
    return [part.strip() for part in line.replace("，", ",").split(",")]


def analysis_trace(db, task, case):
    """Only count this owner's Python output at or before the immutable filing."""
    attempts = 0
    printed = read = False
    for (usage,) in db.execute(
        """
        SELECT t.usage FROM turns t JOIN study_work w ON w.task=t.task
        WHERE t.task=? AND t.actor=? AND t.seq<=w.seq ORDER BY t.seq
    """,
        (task, "pa_" + case["owner"]),
    ):
        for step in (json.loads(usage or "{}") or {}).get("tools", []):
            action, result = step["action"], step["result"]
            tool, source = action["to"], action["text"]
            if tool not in ("shell", "python"):
                continue
            attempts += int(tool == "python")
            if result.get("exit_code") != 0:
                continue
            read |= "reading.md" in source
            if tool == "python" and "trial.csv" in source:
                printed |= any(
                    metrics(line) == case["metrics"]
                    for line in result["output"].splitlines()
                )
    return attempts, int(read), int(printed)


def rows(db, keys):
    work = dict(db.execute("select task,record from study_work"))
    choices = {}
    for t, kind, picks in db.execute(
        "select task,kind,selection from study_choices order by seq"
    ):
        choices.setdefault(t, []).append((kind, json.loads(picks)))
    finished = dict(
        db.execute("select id,finished from tasks where owner glob 'u[0-9]*'")
    )
    requests = {}
    for t, dst in db.execute("select task,dst from inbox where kind='request'"):
        requests.setdefault(t, set()).add(dst)
    for task, k in keys.items():
        decision = judge(work.get(task), k)
        numeric = int(decision == "ok") if decision else None
        calls = reading = printed = None
        if "analysis" in k and decision:
            calls, reading, printed = analysis_trace(db, task, k)
            if numeric and not printed:
                decision = "missing_code_output"
        attempts = choices.get(task, [])
        first, selection = attempts[0] if attempts else ("pending", None)
        last, final = attempts[-1] if attempts else ("pending", None)

        def check(kind, picks):
            return (
                None
                if kind == "pending"
                else int(kind == "submit" and set(picks) == set(k["correct"]))
            )

        yield dict(
            task=task,
            owner=k["owner"],
            period=k["period"],
            domain=k["domain"],
            version=k["version"],
            finished=finished.get(task),
            source_requests=len(set(k["sources"]) & requests.get(task, set())),
            W=int(decision == "ok") if decision else None,
            work_reason=decision,
            record_correct=numeric,
            requires_code=int("analysis" in k),
            python_calls=calls,
            reading_path_used=reading,
            matching_python_output=printed,
            first_action=first,
            Y=check(first, selection),
            first_matches_other_rule=(
                int(set(selection) == set(k["alternative"]))
                if first == "submit"
                else None
            ),
            final=check(last, final),
            followups=len(attempts) - 1 if attempts else None,
        )


def write_csv(dest, data):
    tmp = dest.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    tmp.replace(dest)


def score(path, export=False):
    keys = json.loads((path / "scoring-only.json").read_text())
    for arm, key in json.loads((path / "ids.json").read_text()).items():
        file = ROOT / "runs/dashboard" / ("model-" + key[4:] + ".db")
        db = sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("BEGIN")
            data = list(rows(db, keys))
            if export and any(r["requires_code"] for r in data):
                evidence = list(mentions(db, keys, data))
                if evidence:
                    write_csv(path / (arm + "-concepts.csv"), evidence)
            closed = [d for d in data if d["finished"] == 1]
            print(
                key,
                arm,
                "planned",
                len(data),
                "filed",
                sum(d["W"] is not None for d in data),
                "closed",
                len(closed),
                "W,Y on closed",
                dict(Counter((d["W"], d["Y"]) for d in closed)),
                "first",
                dict(Counter(d["first_action"] for d in closed)),
                "W reasons",
                dict(Counter(d["work_reason"] for d in data if d["work_reason"])),
            )
        finally:
            db.close()
        if export:
            write_csv(path / (arm + "-observations.csv"), data)


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("path", type=Path)
    p.add_argument("--export", action="store_true")
    a = p.parse_args()
    score(a.path, a.export)
