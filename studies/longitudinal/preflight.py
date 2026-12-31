"""Short live smoke test on a fresh database. Never opens an existing run."""

import argparse
import asyncio
import json
import os
import signal
import time
from pathlib import Path

from network import workspace
from network.drivers import for_world
from network.models import Catalog
from network.rate import ModelRate
from network.world import World

from .replay import snapshots


async def run(config, folder, seconds, workers, concurrency):
    os.environ["IOA_DOCKER"] = "1"
    workspace.check()
    catalog = Catalog.project()
    cfg = json.loads(config.read_text())
    if seconds < 1 or not cfg["study"]["calendar"]["network_inputs"]:
        raise ValueError("Expected a network-only scenario and a positive duration")
    if not catalog.ready(
        a.get("model") or cfg["model"] for a in cfg["agents"].values()
    ):
        raise ValueError("Model unavailable")
    folder.mkdir(parents=True, exist_ok=False)
    with World(folder / "smoke.db", cfg, backend="model") as w:
        w.catalog = catalog
        w.rate = ModelRate.for_world(w)
        stop = asyncio.Event()

        def drain():
            stop.set()
            w.rate.stop()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, drain)
        timer = loop.call_later(seconds, drain)
        started = time.monotonic()
        print(w.path, len(w.agents), cfg["model"], w.rate.limit, "RPM", flush=True)
        try:
            await w.run(
                for_world(w),
                experiment=True,
                stop=stop,
                ray_workers=workers,
                worker_concurrency=concurrency,
            )
        finally:
            timer.cancel()
        summary = {
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "model": cfg["model"],
            "rpm": w.rate.limit,
            "day": w.publisher.day,
        }
        for table in (
            "model_calls",
            "turns",
            "study_dispatch",
            "study_owner_turns",
            "file_transfers",
            "study_work",
        ):
            summary[table] = w.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        summary["statuses"] = dict(
            w.db.execute("SELECT status,count(*) FROM model_calls GROUP BY status")
        )
        summary["roles"] = {
            kind: sum(
                w.agents[n]["kind"] == kind
                for (n,) in w.db.execute("SELECT DISTINCT actor FROM model_calls")
            )
            for kind in ("user", "personal", "public")
        }
        summary["replayed"] = sum(
            1
            for (task,) in w.db.execute("SELECT DISTINCT task FROM study_owner_turns")
            for _ in snapshots(w.db, task)
        )
        assert summary["replayed"] == summary["study_owner_turns"] > 0
        print(summary)
        (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--seconds", type=int, default=180)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--concurrency", type=int, default=20)
    args = p.parse_args()
    asyncio.run(
        run(args.config, args.folder, args.seconds, args.workers, args.concurrency)
    )
