"""Freeze network delivery, original dispatch order and offline scoring material."""

import argparse
import csv
import json
import os
import shutil
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .publisher import fingerprint, open_bank


def retime(cfg, seconds):
    """Preserve the within-day order while changing only the clock speed."""
    study = cfg["study"]
    cal = study["calendar"]
    if type(seconds) is not int or seconds < 1:
        raise ValueError("Use positive integer day seconds")
    groups = defaultdict(list)
    for item in study["cases"].values():
        groups[item["day"]].append(item)
    ms = seconds * 1000
    for day, wave in groups.items():
        for i, item in enumerate(sorted(wave, key=lambda k: k["due_ms"])):
            item["due_ms"] = (day - cal["first_day"]) * ms + i * ms // len(wave)
    cal["day_ms"] = ms


def freeze(base, bank, output, day_seconds, *, include_official_posts=False):
    if output.exists():
        raise FileExistsError(output)
    cfg = json.loads((base / "ioa.json").read_text())
    cal = cfg["study"]["calendar"]
    manifest = json.loads((bank / "manifest.json").read_text())
    if (
        cal["graph"] != manifest["kg"]
        or fingerprint(bank / "tasks.sqlite") != cal["bank"]
        or cfg["study"]["arm"] != "ioa"
        or cal.get("remote_payments")
        or cfg["preload_organizations"]
        or not cfg["social"]
    ):
        raise ValueError("Incompatible exposure settings or source versions")
    cal["network_inputs"] = True
    if include_official_posts:
        from .prepare_library import official_posts

        cfg["official_posts"] = official_posts(cfg["agents"])
    if "individual_contacts" not in cfg:
        # Older library exports predate the independent agents' address books.
        from .prepare_library import editor_contacts

        cfg["individual_contacts"] = editor_contacts()
    cfg["study"].setdefault("rpm", 150)
    retime(cfg, day_seconds)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "scenario"
        offline = folder / "offline"
        offline.mkdir(parents=True)
        for name in ("manifest.json", "evaluation.sqlite", "audit.json"):
            shutil.copyfile(bank / name, offline / name)
        for name in (
            "participants.csv",
            "documents.csv",
            "agents.csv",
            "inventory.json",
        ):
            shutil.copyfile(base / name, folder / name)
        cases = cfg["study"]["cases"]
        with (
            (base / "dispatch.csv").open(encoding="utf-8-sig") as inp,
            (folder / "dispatch.csv").open(
                "w", encoding="utf-8-sig", newline=""
            ) as out,
        ):
            r = csv.reader(inp)
            w = csv.writer(out)
            w.writerow(next(r))
            seen = set()
            for row in r:
                case = cases[row[7]]
                if case["ticket"] != row[6] or row[7] in seen:
                    raise ValueError("Invalid dispatch")
                seen.add(row[7])
                row[0] = case["due_ms"]
                w.writerow(row)
            if seen != cases.keys():
                raise ValueError("Incomplete dispatch")
        keyfile = offline / "evaluation.sqlite"
        with (
            closing(open_bank(cal["bank"])) as tasks,
            closing(open_bank(cal["library"])),
            closing(
                sqlite3.connect(keyfile.resolve().as_uri() + "?mode=ro", uri=True)
            ) as keys,
        ):
            remaining = dict(tasks.execute("SELECT ticket,day FROM schedule"))
            if len(remaining) != manifest["tasks"] or set(remaining) != {
                item["ticket"] for item in cases.values()
            }:
                raise ValueError("Unmatched batch")
            assigned = set()
            for task, item in cases.items():
                owner, _, index = task.rpartition("-")
                ticket = item["ticket"]
                if (
                    remaining[ticket] != item["day"]
                    or (owner, ticket) in assigned
                    or cfg["agents"][owner]["agenda"][int(index) - 1] != ticket
                ):
                    raise ValueError(f"Invalid owner assignment {task}")
                assigned.add((owner, ticket))
            total = 0
            concepts = set()
            for ticket, record in keys.execute("SELECT ticket,record FROM keys"):
                row = json.loads(record)
                if (
                    ticket != row["ticket"]
                    or row["day"] != remaining.pop(ticket)
                    or len(row["answers"]) != 6
                    or len(row["brief"]) != 6
                    or not set(row["brief"]) <= set(row["rules"])
                    or not row["work"]
                ):
                    raise ValueError("Mismatched scoring material")
                total += len(row["answers"])
                concepts.update(row["rules"])
            if remaining or len(concepts) != manifest["nodes"]:
                raise ValueError("Incomplete coverage")
        config = folder / "ioa.json"
        config.write_text(json.dumps(cfg, ensure_ascii=False, separators=(",", ":")))
        stats = {
            "nodes": len(cfg["agents"]),
            "official_posts": len(cfg.get("official_posts", {})),
            "tasks": len(cases),
            "unique_tasks": manifest["tasks"],
            "blanks": total,
            "assigned_blanks": 6 * len(cases),
            "knowledge": len(concepts),
            "day_seconds": day_seconds,
            "rpm": cfg["study"]["rpm"],
            "config": fingerprint(config),
            "execution": cal["bank"],
            "library": cal["library"],
            "graph": cal["graph"],
            "evaluation": fingerprint(keyfile),
        }
        (offline / "freeze.json").write_text(json.dumps(stats, indent=2) + "\n")
        folder.rename(output)
        return stats


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("bank", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--day-seconds", type=int, default=2700)
    parser.add_argument("--official-posts", action="store_true")
    args = parser.parse_args()
    print(
        freeze(
            args.base,
            args.bank,
            args.output,
            args.day_seconds,
            include_official_posts=args.official_posts,
        )
    )
