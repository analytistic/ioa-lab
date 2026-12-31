"""Two independent World databases with one shared model quota and a dashboard per arm."""

import argparse
import asyncio
import hashlib
import json
import os
import signal
import time
from pathlib import Path

from network.api import Controller, serve
from network.drivers import for_world
from network.experiments import ExperimentError, Experiments
from network.models import Catalog
from network.rate import ModelRate
from network.scenario import dashboard_scenario
from network.worker_config import MAX_CONCURRENCY, worker_argument

from .build import ROOT, save

DIRECTORY = ROOT / "runs/dashboard"
ARMS = ("ioa", "solo")
PORTS = (18765, 18768)


class StudyController(Controller):
    partner = None
    demo = None

    async def request(self, data, since, view=None):
        # Route a tab to the in-memory demo without switching either study arm.
        if view == "fixture" and self.demo is not None:
            if data is not None and (
                data.get("view") != "fixture"
                or data.get("op") not in {"start", "stop", "pause", "capacity"}
            ):
                raise ExperimentError("本地演示只支持演示操作")
            result = await self.demo.request(data, since, view)
            result["profiles"] = None
        else:
            result = await super().request(data, since, view)
        if self.partner and self.demo is not None:
            arms = sorted(
                (self, self.partner),
                key=lambda c: ARMS.index(c.w.config["study"]["arm"]),
            )
            result["study_views"] = {
                c.view_id: {
                    "port": port,
                    "arm": arm,
                    "status": "running"
                    if c.task
                    else "completed"
                    if c.w.completed()
                    else "idle",
                }
                for c, arm, port in zip(arms, ARMS, PORTS)
            }
        return result

    async def inspect(self, params):
        if params.get("view") == "fixture" and self.demo is not None:
            return await self.demo.inspect(params)
        return await super().inspect(params)

    def control(self, data):
        if data.get("op") in ("mode", "select", "create", "delete"):
            raise ExperimentError("请通过顶部菜单切换演示或实验组。")
        super().control(data)

    def state(self, since):
        state = super().state(since)
        if self.partner:
            state["pair"] = {
                "arm": self.w.config["study"]["arm"],
                "other": self.partner.view_id,
                "port": PORTS[ARMS.index(self.partner.w.config["study"]["arm"])],
                "status": "running" if self.partner.task else "idle",
                "user_decisions": self.w.db.execute(
                    "SELECT count(distinct task) FROM study_choices"
                ).fetchone()[0],
                "work": self.w.db.execute("SELECT count(*) FROM study_work").fetchone()[
                    0
                ],
            }
        return state


def load_prepared(path):
    if (path / "ids.json").exists():
        raise ValueError("Existing pair. Resume without --prepared.")
    info = json.loads((path / "manifest.json").read_text())
    if info.get("variant") != "research-code-v1":
        raise ValueError("Expected a prepared research-code study.")
    configs = []
    for arm in ARMS:
        data = (path / (arm + ".json")).read_bytes()
        if hashlib.sha256(data).hexdigest() != info["hashes"][arm]:
            raise ValueError("Study configuration changed")
        cfg = json.loads(data)
        if cfg["study"]["arm"] != arm:
            raise ValueError("Wrong study arm")
        configs.append(cfg)
    return configs


def create_pair(path, *, prepared=False):
    cfgs = load_prepared(path) if prepared else save(path)
    exp = Experiments(DIRECTORY)
    ids = []
    for cfg in cfgs:
        key, w = exp.create(cfg)
        ids.append(key)
        w.close()
    (path / "ids.json").write_text(json.dumps(dict(zip(ARMS, ids))))
    return ids


def prepare(
    path,
    create,
    limit,
    ray_workers=1,
    worker_concurrency=MAX_CONCURRENCY,
    *,
    prepared=False,
):
    if prepared and os.getenv("IOA_DOCKER") != "1":
        raise ValueError("Research tasks require IOA_DOCKER=1")
    if create or prepared:
        ids = create_pair(path, prepared=prepared)
    else:
        mapping = json.loads((path / "ids.json").read_text())
        ids = [mapping[arm] for arm in ARMS]
    catalog = Catalog.project(DIRECTORY)
    controllers = []
    for arm, key in zip(ARMS, ids):
        c = StudyController(
            DIRECTORY,
            dashboard_scenario(),
            catalog=catalog,
            ray_workers=ray_workers,
            worker_concurrency=worker_concurrency,
        )
        c.select(key)
        if c.w.config["study"]["arm"] != arm or not c.ready():
            raise RuntimeError("Invalid world or unavailable model")
        for_world(c.w)
        controllers.append(c)
    ioa, solo = controllers
    ModelRate.share(ioa.w.rate, solo.w.rate, limit=limit)
    ioa.partner, solo.partner = solo, ioa
    ioa.demo = solo.demo = Controller(DIRECTORY, dashboard_scenario(), catalog=catalog)
    return controllers


async def guard(cs, end):
    while not end.is_set():
        await asyncio.sleep(12)
        for c in cs:
            if not c.task:
                continue
            db = c.w.db
            errors = db.execute(
                "SELECT status,error FROM model_calls WHERE ended IS NOT NULL ORDER BY ended DESC LIMIT 30"
            ).fetchall()
            if len(errors) == 30 and all(
                r[0] == "error"
                and r[1]
                in ("AdapterFailure", "TimeoutExpired", "RateLimited", "RuntimeError")
                for r in errors
            ):
                print("Provider failure streak, pausing both arms", flush=True)
                for cc in cs:
                    if cc.task:
                        cc.control({"op": "stop"})
                break
            counts = db.execute(
                'SELECT count(*),sum(status="committed") FROM model_calls'
            ).fetchone()
            print(
                time.strftime("%T"),
                c.model_id,
                *counts,
                "rpm",
                c.w.rate.state()["actual"],
                "done",
                db.execute(
                    "SELECT count(*) FROM tasks WHERE finished=1 AND owner like 'u%'"
                ).fetchone()[0],
                flush=True,
            )


async def main(args):
    os.umask(0o077)
    loop = asyncio.get_running_loop()
    cs = prepare(
        args.path,
        args.create,
        args.rpm,
        args.ray_workers,
        args.worker_concurrency,
        prepared=args.prepared,
    )
    end = asyncio.Event()
    for sig in [signal.SIGTERM, signal.SIGINT]:
        loop.add_signal_handler(sig, end.set)
    servers = [asyncio.create_task(serve(c, p, 8766, end)) for c, p in zip(cs, PORTS)]
    await asyncio.sleep(0.3)
    for server in servers:
        if server.done():
            server.result()
    for c in cs:
        print(
            c.view_id,
            c.w.config["study"]["arm"],
            len(c.w.ips),
            "agents,",
            len(c.w.pa),
            "owners",
            flush=True,
        )
        if args.start in ("both", c.w.config["study"]["arm"]) and not c.w.completed():
            c.control({"op": "start"})
    monitor = asyncio.create_task(guard(cs, end))
    try:
        await asyncio.gather(*servers)
    finally:
        monitor.cancel()
        demo = cs[0].demo
        if demo.task:
            demo.control({"op": "stop"})
            await demo.task
        demo.w.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    worker_argument(p)
    p.add_argument("path", type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--create", action="store_true")
    group.add_argument(
        "--prepared",
        action="store_true",
        help="Register an offline research-code pack once",
    )
    p.add_argument(
        "--start",
        nargs="?",
        const="both",
        choices=("both", *ARMS),
        help="Auto-start only this arm, or both when no arm is given.",
    )
    p.add_argument("--rpm", type=int)
    asyncio.run(main(p.parse_args()))
