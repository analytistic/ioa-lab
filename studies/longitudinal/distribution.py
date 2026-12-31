"""Prepare a chronological IoA scenario offline. Never load the scoring database."""

import argparse
import csv
import json
import os
import random
import shutil
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from . import build, owners, publisher

# These are broad professional circles. They never depend on a particular batch.
CIRCLES = {
    "B": {"payments", "ledger", "food", "diversity"},
    "R": {"evidence", "hri", "diversity", "food"},
    "F": {"risk", "ledger", "payments"},
}


def initial_book(agents, person, seed):
    rng = random.Random(f"{seed}/contacts/{person['id']}")
    offices = sorted(
        n for n, a in agents.items() if a.get("service_mode") == "organization"
    )
    local = [n for n in offices if n.split("_")[0] in CIRCLES[person["domain"]]]
    peers = rng.sample(local, 2)
    peers.append(rng.choice([n for n in offices if n not in peers]))
    return sorted(peers)


def public_network():
    cfg, _ = build.public_network()
    cfg["model"] = "hy4-flash"
    for name, node in cfg["agents"].items():
        topic, region, role = name.split("_")
        label = f"{topic.title()} ({region.upper()})"
        if role == "editor":
            label += " independent analyst and community writer"
        else:
            label += " " + ("registry" if role == "office" else "methods lab")
        node["card_description"] = label + "."
        node["identity"] = (
            label
            + ". You may share public records in direct replies. Keep private requests confidential."
        )
        node.pop("knowledge", None)
    return cfg


def install_bank(path):
    digest = publisher.fingerprint(path)
    publisher.BANKS.mkdir(parents=True, exist_ok=True)
    dest = publisher.BANKS / (digest + ".sqlite")
    if not dest.exists():
        with TemporaryDirectory(dir=publisher.BANKS) as folder:
            copy = Path(folder) / "tasks.sqlite"
            shutil.copyfile(path, copy)
            if publisher.fingerprint(copy) != digest:
                raise ValueError("Task bank changed during import")
            copy.chmod(0o400)
            copy.replace(dest)
    return digest


def read_projects(bank, cfg, manifest):
    projects = defaultdict(list)
    holders = {}
    public = set(cfg["agents"])
    # Old snapshots assigned two checks to each desk. New banks may group four.
    rules_per_desk = manifest.get("rules_per_desk", 2)
    if type(rules_per_desk) is not int or rules_per_desk not in (2, 4):
        raise ValueError("Invalid rules per desk")
    for ticket, project, step, day, domain, level, title, desks in bank.execute(
        """SELECT ticket,project,step,day,domain,level,title,json_extract(packet,'$.case.public_records')
           FROM schedule JOIN packets USING(ticket) ORDER BY project, step"""
    ):
        nodes = set(json.loads(desks))
        if not (
            publisher.TICKET.fullmatch(ticket)
            and ticket == f"{project}T{step:02}"
            and project[0] in domain
            and step == len(projects[project]) + 1
            and day == manifest["days"][step - 1]
            and nodes <= public
            and level in (0, 1, 2)
            and len(nodes) * rules_per_desk == (8, 16, 24)[level]
        ):
            raise ValueError(f"Mismatched project or archive for {ticket}")
        holders[ticket] = nodes
        projects[project].append((ticket, day, domain, level, title))
    if len(holders) != manifest["tasks"] or not all(
        len(items) == len(manifest["days"]) for items in projects.values()
    ):
        raise ValueError("Incomplete bank")
    return projects, holders


def bind(bank_path, *, day_seconds=600, seed=build.SEED, users=None):
    manifest = json.loads((bank_path / "manifest.json").read_text())
    days = manifest["days"]
    if (
        manifest["version"] != "chronological-v2"
        or day_seconds < 1
        or days != sorted(set(days))
        or not days
        or days[0] < 1
    ):
        raise ValueError("Invalid calendar")
    digest = install_bank(bank_path / "tasks.sqlite")
    cfg = public_network()
    with closing(publisher.open_bank(digest)) as db:
        projects, holders = read_projects(db, cfg, manifest)
    people = owners.cohort(len(projects) if users is None else users, seed)
    pools = defaultdict(list)
    for project in projects:
        pools[project[0]].append(project)
    sizes = Counter(p["domain"] for p in people)
    if sizes.keys() != pools.keys() or any(
        sizes[d] < len(pool) for d, pool in pools.items()
    ):
        raise ValueError("Every project needs a matching user")
    # Assign the whole series. No user repeats a ticket, and a shared ticket
    # retains a single release date and a single reference answer.
    for domain, pool in pools.items():
        rng = random.Random(f"{seed}/projects/{domain}")
        rng.shuffle(pool)
        copies, extra = divmod(sizes[domain], len(pool))
        if copies > 1 or extra:
            pools[domain] = pool * copies + pool[:extra]
            rng.shuffle(pools[domain])
    ms = day_seconds * 1000
    cfg["study"].update(
        seed=seed,
        variant=manifest["version"],
        checkpoints=[],
        calendar={
            "first_day": days[0],
            "last_day": days[-1],
            "day_ms": ms,
            "bank": digest,
            "graph": manifest["kg"],
        },
    )
    # Permute each wave independently and spread starts within that date.
    offsets = {}
    for day in days:
        order = [p["id"] for p in people]
        random.Random(f"{seed}/starts/{day}").shuffle(order)
        for index, uid in enumerate(order):
            offsets[day, uid] = (day - days[0]) * ms + index * ms // len(order)
    assignments, schedule = [], []
    for person in people:
        uid = person["id"]
        assistant = "pa_" + uid
        domain = person["domain"]
        contacts = initial_book(cfg["agents"], person, seed)
        cfg["personal_contacts"][assistant] = contacts
        project = pools[domain].pop()
        items = projects[project]
        jobs = [
            {"domain": domain, "goal": ticket, "concepts": []} for ticket, *_ in items
        ]
        cfg["agents"].update(owners.agents(person, jobs))
        cross = sum(len(row[2]) > 1 for row in items)
        assignments.append(
            [
                uid,
                person["name"],
                person["role"],
                owners.DOMAINS[domain],
                assistant,
                project,
                len(items) - cross,
                cross,
                " ".join(contacts),
            ]
        )
        for step, (ticket, day, topics, level, title) in enumerate(items, 1):
            task = f"{uid}-{step:06}"
            due = offsets[day, uid]
            cfg["study"]["cases"][task] = {"ticket": ticket, "day": day, "due_ms": due}
            schedule.append(
                [
                    due,
                    day,
                    uid,
                    assistant,
                    project,
                    step,
                    ticket,
                    task,
                    topics,
                    ("简单", "中等", "困难")[level],
                    title,
                    len(holders[ticket].intersection(contacts)),
                ]
            )
    return cfg, assignments, sorted(schedule)


def export(folder, bank, **options):
    cfg, assignments, schedule = bind(bank, **options)
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "ioa.json").write_text(
        json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
    )
    for name, header, rows in (
        (
            "participants",
            "用户,姓名,职业,领域,助手,项目,本领域任务,跨领域任务,初始通讯录",
            assignments,
        ),
        (
            "dispatch",
            "计划发放毫秒,模拟日,用户,助手,项目,期,批号,运行任务ID,领域,难度,主题,初始联系人中持有资料的节点数",
            schedule,
        ),
    ):
        with (folder / (name + ".csv")).open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(header.split(","))
            writer.writerows(rows)
    print(
        f"{len(assignments)} users, {len(schedule)} tasks, {len(cfg['agents'])} nodes"
    )
    print(
        "Initial contacts holding records per task:",
        dict(Counter(row[-1] for row in schedule)),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--day-seconds", type=int, default=600)
    parser.add_argument(
        "--users", type=int, help="Share each project among same-domain users"
    )
    parser.add_argument("--seed", type=int, default=build.SEED)
    args = parser.parse_args()
    os.umask(0o077)
    export(
        args.folder,
        args.bank,
        day_seconds=args.day_seconds,
        seed=args.seed,
        users=args.users,
    )
