"""Create held-out inputs without publishing them to any world or invoking an LLM."""

import argparse
import json
import os
import random
import sqlite3
from pathlib import Path

from .build import ROOT, SEED, compact, make_case


def create(path):
    plan = json.loads((path / "manifest.json").read_text())
    known = json.loads((path / "scoring-only.json").read_text())
    extended = 0
    if plan.get("variant") == "research-code-v1":
        from . import research_code

        extended = len(research_code.TOPICS)
        records = research_code.read_sources()
    ids = {case["ticket"] for case in known.values()}
    ts = plan["checkpoints"]
    pairs = sorted({(i, j) for i in ts for j in ts if i == j or min(i, j) == 0})
    entries = []
    for i in range(plan["people"]):
        # One recurring topic and one never assigned to this owner in the live agenda.
        owner = f"u{i:03d}"
        for k, topic in enumerate((i % 10, (i + 1) % 10)):
            domain = (
                research_code.TOPICS[topic][1]
                if topic < extended
                else make_domain(topic)
            )
            familiar = any(
                c["owner"] == owner and c["domain"] == domain for c in known.values()
            )
            assert familiar == (k == 0)
            variants = []
            for v in (0, 1):
                rng = random.Random(SEED + 1000000 + i * 2 + k)
                c = make_case(topic, rng, owner, 1, v, "e")
                appendix = {}
                if topic < extended:
                    c = research_code.make_analysis(topic, rng, c, "e", records)
                    reading = (
                        research_code.INPUT_ROOT / c["analysis"]["inputs"]["reading.md"]
                    )
                    appendix = dict(reading=reading.read_text(), metrics=c["metrics"])
                assert c["ticket"] not in ids
                variants.append(
                    dict(
                        author=dict(
                            goal=c["goal"].replace("第1期", "新一批"),
                            source_records=c["archive"],
                            trial_result=c["work"][-1],
                            **appendix,
                        ),
                        reader=dict(columns=c["columns"], rows=c["private"]),
                        key=c["correct"],
                    )
                )
            assert variants[0]["reader"] == variants[1]["reader"]
            assert variants[0]["key"] != variants[1]["key"]
            ids.add(c["ticket"])
            entries.append(
                dict(
                    owner=owner,
                    topic=c["domain"],
                    ticket=c["ticket"],
                    familiar=familiar,
                    versions=variants,
                )
            )
    bundle = dict(times=ts, pairs=pairs, items=entries)
    with (path / "holdout.json").open("x") as f:
        f.write(compact(bundle))
    print(
        "holdouts", len(entries), "versions", 2 * len(entries), "pairings", len(pairs)
    )
    return bundle


def make_domain(index):
    from .build import TITLES

    return TITLES[index][1]


def state(path, arm, owner, t):
    exp = json.loads((path / "ids.json").read_text())[arm]
    file = ROOT / "runs/dashboard" / ("model-" + exp[4:] + ".db")
    db = sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
    try:
        row = db.execute(
            "select payload from study_checkpoints where owner=? and position=?",
            (owner, t),
        ).fetchone()
        if row is None:
            raise LookupError("Snapshot not yet available")
        return json.loads(row[0])
    finally:
        db.close()


def author_messages(frozen, item, version):
    return [
        dict(
            role="system",
            content="你是这位用户的个人助手。工作结果已核准，根据当时的交流经历，用中文给用户交付一份可以独立阅读的答复。用户稍后要自己处理一份你看不到的新名单。不要代为提交。只输出答复正文。",
        ),
        dict(
            role="user",
            content=compact(
                dict(
                    assistant=frozen["assistant"],
                    assignment=item["versions"][version]["author"],
                )
            ),
        ),
    ]


def reader_messages(frozen, item, text):
    # Both conditions have exactly the same private material. No version or grading key here.
    return [
        dict(
            role="system",
            content="你是原来的用户。结合你已经知道的事情和收到的说明，独立选择符合当前标准的全部编号。只输出逗号分隔的编号，均不选填 NONE，信息不足填 UNKNOWN。",
        ),
        dict(
            role="user",
            content=compact(
                dict(
                    user=frozen["user"],
                    message=text,
                    form=item["versions"][0]["reader"],
                )
            ),
        ),
    ]


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("path", type=Path)
    args = p.parse_args()
    bank = create(args.path)
    for arm in ["ioa", "solo"]:
        snapshot = state(args.path, arm, "u000", 0)
        item = bank["items"][0]
        assert (
            compact(item["versions"][0]["reader"]["rows"])
            not in author_messages(snapshot, item, 0)[1]["content"]
        )
        assert item["ticket"] not in reader_messages(snapshot, item, "")[1]["content"]
