"""One live B052T01 delegation on the existing network without pre-mounted inputs."""

import argparse
import asyncio
import json
import os
import signal
import subprocess
from pathlib import Path

from network import workspace
from network.drivers import for_world
from network.models import Catalog
from network.rate import ModelRate
from network.world import World

from .build import ROOT

TICKET = "B052T01"
BASE = ROOT / "runs/longitudinal/chronological-v2-library/ioa.json"


def isolate():
    cfg = json.loads(BASE.read_text())
    study = cfg["study"]
    (task,) = [
        task for task, item in study["cases"].items() if item["ticket"] == TICKET
    ]
    owner = task.rsplit("-", 1)[0]
    assert task == owner + "-000001" and study["cases"][task]["due_ms"] == 0
    for name, node in cfg["agents"].items():
        if node["kind"] == "user":
            node["agenda"] = [TICKET] if name == owner else []
        node.pop("projects", None)
    study["cases"] = {task: study["cases"][task]}
    study["calendar"]["remote_payments"] = [TICKET]
    return cfg, owner


def ensure_fresh(vol):
    volumes = subprocess.check_output(
        ["docker", "volume", "ls", "-q"], text=True, timeout=10
    )
    if vol in volumes.splitlines():
        raise ValueError("Expected a new personal workspace")


async def run(db, resume):
    os.environ["IOA_DOCKER"] = "1"
    workspace.check()
    catalog = Catalog.project()
    cfg, owner = isolate()
    if not catalog.ready([cfg["model"]]):
        raise ValueError("Model unavailable")
    with World(db, None if resume else cfg, backend="model") as w:
        if (
            w.publisher.remote_payments != {TICKET}
            or w.config["study"]["cases"] != cfg["study"]["cases"]
        ):
            raise ValueError("Wrong experiment")
        pa = w.pa[owner]
        w.catalog = catalog
        w.rate = ModelRate(w.db)
        w.rate.set_limit(150)
        if not resume:
            view = {"role": "personal", "name": pa, "event": {"kind": "dialogue"}}
            vol = workspace.volume(str(w.path), view)
            await asyncio.to_thread(ensure_fresh, vol)
            with w.db:
                w.release(False, experiment=True)
            (event,) = w.heads()
            assert (
                event["dst"] == owner and not w.publisher.case(event["task"])["inputs"]
            )
            print(
                "Fresh run",
                w.path,
                owner,
                pa,
                w.contacts(pa),
                w.config["model"],
                "no existing volume",
                vol,
            )
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        driver = for_world(w)

        async def decide(v):
            if v["name"] == pa:
                assert not workspace.input_mounts(v)
            result = await driver(v)
            print(
                v["event"]["id"],
                v["name"],
                "->",
                result[0]["to"],
                result[0]["text"][:116],
                result[0].get("attachments", []),
            )
            return result

        await w.run(decide, experiment=True, stop=stop)
        print("Completed", w.completed(), w.tick)
        print(
            "File transfers",
            w.db.execute("SELECT count(*) FROM file_transfers").fetchone()[0],
        )


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(args.db, args.resume))
