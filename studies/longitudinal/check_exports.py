"""Verify every task slice against its frozen worksheet, without models or scoring keys."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from network import attachments, workspace
from network.world import World

from .batch_export import CORE, files


def check(config):
    if not config["study"]["calendar"].get("network_inputs"):
        raise ValueError("Use a network-input scenario")
    stats = Counter()
    sources = Counter()
    with (
        TemporaryDirectory() as tmp,
        patch.object(workspace, "INPUT_ROOT", Path(tmp) / "unused"),
        World(Path(tmp) / "preflight.db", config, backend="model") as w,
    ):
        pub = w.publisher
        cal = config["study"]["calendar"]
        grants = pub.library.grants
        assert set(w.plans) == set(w.pa) | {
            n for n in w.agents if "projects" in w.agents[n]
        }
        assert {v["ticket"] for v in pub.cases.values()} == {
            t for (t,) in pub.bank.execute("SELECT ticket FROM schedule")
        }
        assert all(
            w.plans[k.rpartition("-")[0]][int(k.rpartition("-")[2]) - 1]
            == item["ticket"]
            for k, item in pub.cases.items()
        )
        groups = defaultdict(list)
        for task, item in pub.cases.items():
            groups[item["day"]].append((task, item))
        for day, items in sorted(groups.items()):
            # Set the active instant only inside this throwaway database.
            pub.day = day
            pub.elapsed = (day - cal["first_day"] + 1) * cal["day_ms"] - 1
            for task, item in items:
                ticket = item["ticket"]
                scheduled, packet = pub.packet(ticket)
                assert scheduled == day
                prev = pub.day
                pub.day = day - 1
                assert not pub.case(task)
                pub.day = prev
                assert pub.request(task, ticket) == packet["goal"]
                visible = pub.case(task)
                assert (
                    visible["inputs"] == {} and "/input/" not in visible["assignment"]
                )
                assert all(n not in visible["assignment"] for n in grants)
                brief, trial = pub.bank.execute(
                    "SELECT reading,trial FROM packets WHERE ticket=?", (ticket,)
                ).fetchone()
                for filename, data in (("reading.md", brief), ("trial.csv", trial)):
                    assert (
                        hashlib.sha256(data.encode()).hexdigest()
                        == packet["case"]["inputs"][filename]
                    )
                rows = list(csv.DictReader(io.StringIO(trial)))
                sources.update(r["source"] for r in rows)
                if len({r["source"] for r in rows}) > 1:
                    stats["mixed_source_tasks"] += 1
                # Check each distinct nonempty permission set once, including overlap.
                rights = defaultdict(set)
                for i, r in enumerate(rows, 1):
                    assert int(r["published"]) <= day
                    if r["source"] == "doc":
                        rights[
                            "doc", pub.documents[r["row_ref"].rsplit("#", 1)[0]][0]
                        ].add(i)
                    else:
                        rights["series", r["source"]].add(i)
                combined = set()
                checked = set()
                for n in sorted(pub.institutions):
                    shelf, series = grants[n]
                    allowed = set(rights.get(("doc", shelf), ()))
                    for s in series:
                        allowed.update(rights.get(("series", s), ()))
                    key = frozenset(allowed)
                    if not key or key in checked:
                        continue
                    checked.add(key)
                    parts = files(pub, n, ticket)
                    attachments.validate(parts)
                    csv_part, note = parts
                    assert note.raw == brief.encode()
                    actual = list(csv.DictReader(io.StringIO(csv_part.raw.decode())))
                    assert [int(row["batch_row"]) for row in actual] == sorted(allowed)
                    for row in actual:
                        i = int(row["batch_row"])
                        assert all(rows[i - 1][k] == row[k] for k in CORE), (
                            ticket,
                            n,
                            i,
                            row,
                        )
                        combined.add(i)
                    stats["slices"] += 1
                assert combined == set(range(1, len(rows) + 1)), ticket
                stats["tasks"] += 1
                stats["batch_rows"] += len(rows)
            stats["days"] += 1
        count, distinct = w.db.execute(
            "SELECT count(*), count(DISTINCT ticket) FROM study_dispatch"
        ).fetchone()
        assert count == len(pub.cases)
        stats["unique_tasks"] = distinct
        assert not workspace.INPUT_ROOT.exists()
    return {
        **stats,
        "by_source": dict(sources),
        "bank": cal["bank"],
        "library": cal["library"],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    print(json.dumps(check(json.loads(p.parse_args().config.read_text())), indent=2))
