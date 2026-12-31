"""Check a prepared library offline, using the real network tool path."""

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from network import tools, workspace
from network.world import World


async def check(folder):
    cfg = json.loads((folder / "ioa.json").read_text())
    stats = Counter()
    with (
        TemporaryDirectory() as tmp,
        patch.object(workspace, "INPUT_ROOT", Path(tmp) / "inputs"),
        World(Path(tmp) / "world.db", cfg, backend="model") as w,
    ):
        pub = w.publisher
        lib = pub.library
        assert lib is not None
        with w.db:
            w.release(False, experiment=True)
        assert pub.day == 35 and len(w.pa) == sum(
            a["kind"] == "user" for a in cfg["agents"].values()
        )

        async def search(agent, text):
            v = {"name": agent, "role": "public", "event": {"kind": "request"}}
            node = w.agents[agent]
            allowed = tools.available(node, v, w, None)
            return await tools.execute(
                {"to": "kb_search", "text": text}, allowed, node, v, w, None
            )

        groups = set()
        for agent, (shelf, streams) in lib.grants.items():
            current = await search(agent, "catalog")
            assert current["series"] == streams
            assert all(doc["document"] for doc in current["results"])
            stats["nodes_with_released_docs_day35"] += bool(current["results"])
            stats["nodes_with_docs_day366"] += bool(lib.catalog(shelf, 366))
            if w.agents[agent]["service_mode"] == "individual":
                assert not streams
            groups.add(shelf)
        assert len(groups) == 20
        assert (await search("payments_e_lab", "境外访问本地收单"))["results"][0][
            "document"
        ] == "dab-manual"
        ticket = pub.bank.execute(
            "SELECT ticket FROM schedule WHERE day=? ORDER BY ticket LIMIT 1",
            (pub.first,),
        ).fetchone()[0]
        holders = set(pub.packet(ticket)[1]["case"]["public_records"])
        assert not (await search(min(pub.institutions - holders), ticket))["results"]
        assert (await search(min(pub.institutions & holders), ticket))["results"]
        for m in w.heads():
            v = w.view(m)
            if m["kind"] == "initiative":
                assert "public_example" not in v["initiative"]
                stats["independent_initiatives"] += 1
            elif m["kind"] == "start":
                assert "kb_search" not in tools.available(
                    w.agents[m["dst"]], v, w, None
                )
        for shelf, doc, n, day, zh, en in lib.db.execute(
            "SELECT shelf,doc,n,day,zh,en FROM passages WHERE zh!=''"
        ):

            def contains(results, doc=doc, n=n):
                return any(
                    d["document"] == doc and d["line"] == n for d in results["results"]
                )

            other = "payments_e" if shelf != "payments_e" else "ledger_w"
            for word in (zh, en):
                assert contains(lib.search(shelf + "_lab", day, word)), (doc, n, word)
                assert not contains(lib.search(shelf + "_lab", day - 1, word)), (
                    doc,
                    n,
                    word,
                )
                assert not contains(lib.search(other + "_lab", 366, word)), (
                    doc,
                    n,
                    word,
                )
                stats["keyword_checks"] += 1
            assert not contains(lib.search(other + "_office", 366, f"{doc}:{n}"))
            stats["dated_concepts"] += 1
        for series, size in lib.db.execute(
            "SELECT series,count(*) FROM observations GROUP BY series"
        ):
            name = next(
                n for n, (_, streams) in lib.grants.items() if series in streams
            )
            for i in (1, size // 2, size):
                q = f"{series}:{i}"
                d = lib.db.execute(
                    "SELECT day FROM observations WHERE series=? AND n=?", (series, i)
                ).fetchone()[0]
                assert lib.search(name, d, q)["results"][0]["values"]["day"] == d
                assert not lib.search(name, d - 1, q)["results"]
                assert not lib.search("venture_w_editor", 366, q)["results"]
                stats["dated_row_samples"] += 1
        stats["model_calls"] = w.db.execute(
            "SELECT count(*) FROM model_calls"
        ).fetchone()[0]
        assert not stats["model_calls"]
    return dict(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    print(json.dumps(asyncio.run(check(p.parse_args().directory)), indent=2))
