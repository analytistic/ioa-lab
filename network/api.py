"""Loopback control API. No frontend assets or browser dependencies."""

import argparse
import asyncio
import json
import os
import random
import signal
import threading
import time
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from transport import configured

from . import inspection, knowledge_clock, observations, social, workspace
from .drivers import for_world
from .experiments import ExperimentError, Experiments
from .models import Catalog, check_id
from .rate import ModelRate
from .resources import ResourceMonitor
from .routing import identifiers
from .scenario import dashboard_scenario
from .worker_config import (
    MAX_CONCURRENCY,
    MODEL_SLOTS,
    WorkerConfig,
    worker_argument,
)
from .world import World

# Kept as a handler ceiling only for the scripted demo.
WORKERS = MODEL_SLOTS


class Controller:
    def __init__(
        self,
        directory,
        config,
        *,
        catalog=None,
        offline=None,
        ray_workers=0,
        worker_concurrency=MAX_CONCURRENCY,
    ):
        self.defaults = (
            WorkerConfig(ray_workers, worker_concurrency) if ray_workers else None
        )
        self.worker_config = self.defaults
        self.monitor = ResourceMonitor()
        self.directory = Path(directory)
        self.scoring_sources = [self.directory.parent / "offline"]
        if offline is not None:
            self.scoring_sources.insert(0, Path(offline))
        self.accuracy = None
        self.config = config
        # Scheduled research packets require a model driver and file mounts.
        self.demo_config = (
            dashboard_scenario() if "calendar" in config.get("study", {}) else config
        )
        self.worlds = {}
        self.experiments = Experiments(self.directory)
        self.catalog = catalog or Catalog(self.directory)
        self.model_id = None
        self.overrides = {}
        self.mode = "fixture"
        self.task = None
        self.error = ""
        self.started = None
        self.elapsed = Counter()
        self.load(self.mode)

    @property
    def view_id(self):
        return self.model_id if self.mode == "model" else "fixture"

    def load(self, mode):
        if mode == "fixture":
            if mode not in self.worlds:
                self.worlds[mode] = World(None, self.demo_config, backend=mode)
            self.mode = mode
            self.w = self.worlds[mode]
            self.error = ""
        elif mode == "model":
            self.select(self.model_id or next(reversed(self.experiments.items), None))
        else:
            raise ValueError("模式无效")

    def select(self, key):
        if key is None:
            key, w = self.experiments.create(self.config)
        elif self.model_id == key:
            w = self.worlds["model"]
        else:
            w = self.experiments.open(key)
        w.catalog = self.catalog
        if w.rate is None:
            w.rate = ModelRate.for_world(w)
        w.rate.refresh()
        if not w.config.get("model") and self.catalog.default():
            w.config["model"] = self.catalog.default()
            with w.db:
                w.db.execute(
                    "INSERT OR IGNORE INTO default_model VALUES(1,?)",
                    (w.config["model"],),
                )
        if self.model_id and self.model_id != key:
            previous = self.worlds["model"]
            self.overrides[self.model_id] = (
                previous.paused.copy(),
                {n: previous.agents[n]["max_parallel_ips"] for n in previous.ips},
            )
            previous.close()
        if key in self.overrides:
            w.paused, capacities = self.overrides.pop(key)
            for n, value in capacities.items():
                w.agents[n]["max_parallel_ips"] = value
        if self.model_id != key:
            self.accuracy = None
            if w.publisher and w.publisher.monitor:
                from studies.longitudinal.accuracy import Accuracy

                self.accuracy = Accuracy.load(
                    w.config["study"]["calendar"], self.scoring_sources
                )
        self.mode = "model"
        self.model_id = key
        self.w = self.worlds["model"] = w
        if self.defaults:
            self.worker_config = WorkerConfig.load(w.db, self.defaults)
        self.elapsed["model"] = self.experiments.items[key]["elapsed"]
        self.error = ""

    def delete(self, key):
        current = key == self.model_id
        self.experiments.delete(key, self.worlds.get("model") if current else None)
        self.overrides.pop(key, None)
        if current:
            self.worlds.pop("model")
            self.accuracy = None
            self.model_id = None
            if self.mode == "model":
                self.load("fixture")
                if self.experiments.items:
                    # A remaining database may be running in the CLI. In that
                    # case the deletion still succeeded and the demo is safe.
                    try:
                        self.select(next(reversed(self.experiments.items)))
                    except ExperimentError:
                        pass

    async def run(self, decide):
        async def turn(v):
            if self.mode == "fixture":
                await asyncio.sleep(
                    random.uniform(1.4, 2.7)
                    if v["role"] == "public"
                    else random.uniform(0.65, 1.5)
                )
            return await decide(v)

        try:
            await self.w.run(
                turn,
                workers=WORKERS if self.mode == "fixture" else None,
                experiment=True,
                ray_workers=self.worker_config.workers if self.worker_config else 0,
                worker_concurrency=self.worker_config.concurrency
                if self.worker_config
                else MAX_CONCURRENCY,
                stop=self.stop,
            )
        except Exception as e:
            self.error = type(e).__name__
        finally:
            self.elapsed[self.mode] += time.monotonic() - self.started
            self.started = None
            self.task = None
            if self.mode == "model":
                self.experiments.save_time(self.model_id, self.elapsed["model"])
                # Recompute from durable rows, including attempts before a restart.
                try:
                    final = self.report()
                    with self.w.db:
                        self.w.db.execute(
                            "INSERT OR REPLACE INTO final_report VALUES(1,?)",
                            (json.dumps(final, ensure_ascii=False),),
                        )
                except Exception as exc:
                    self.error = type(exc).__name__

    def models(self):
        default = self.w.config.get("model") or self.catalog.default()
        return {n: a.get("model") or default for n, a in self.w.agents.items()}

    def ready(self):
        if not self.catalog.saved and not self.catalog.defaults:
            return configured()
        if self.mode != "model":
            return self.catalog.ready([self.catalog.default()])
        return self.catalog.ready(self.models().values())

    def assign_model(self, actors, model):
        check_id(model)
        if not self.catalog.get(model).enabled:
            raise ExperimentError("该模型已关闭，请在全局配置中启用")
        current = self.models()
        changed = [actor for actor in actors if current[actor] != model]
        with self.w.db:
            for actor in changed:
                observations.log(
                    self.w.db, None, None, actor, "model", name=model, instant=True
                )
        for actor in changed:
            self.w.agents[actor]["model"] = model
        self.w.operations.wake()

    def configure_model(self, data):
        name = data.get("model")
        check_id(name)
        assigned = self.models() if self.mode == "model" else {}
        affected = [n for n, model in assigned.items() if model == name]
        replacement = data.get("replacement")
        if not data.get("enabled") and affected and (self.task or replacement):
            available = {
                p["model"]
                for p in self.catalog.profiles(assigned.values())
                if p["enabled"] and p["has_key"] and p["model"] != name
            }
            if replacement not in available:
                raise ExperimentError("当前有节点使用该模型，关闭前请选择替代模型")
        if data.get("apply_all") and (not data.get("enabled") or self.mode != "model"):
            raise ExperimentError("请先选择模型实验并启用模型")
        self.catalog.save(data)
        if "model" in self.worlds:
            self.worlds["model"].rate.refresh()
        if self.mode != "model":
            return
        if not self.w.config.get("model") and self.catalog.default():
            default = self.catalog.default()
            with self.w.db:
                self.w.db.execute(
                    "INSERT OR IGNORE INTO default_model VALUES(1,?)", (default,)
                )
            self.w.config["model"] = default
        if data.get("apply_all"):
            self.assign_model(assigned, name)
        elif not data["enabled"] and replacement and affected:
            self.assign_model(affected, replacement)

    def report(self):
        report = inspection.report(self.w.db)
        if self.w.config.get("social"):
            report["social"] = social.stats(self.w.db)
        return dict(
            report,
            view=self.view_id,
            elapsed_sec=int(
                self.elapsed[self.mode]
                + (time.monotonic() - self.started if self.started else 0)
            ),
            active=bool(self.task),
            completed=self.w.completed(),
            node_models=self.models() if self.mode == "model" else {},
            labels={n: a.get("label", n) for n, a in self.w.agents.items()},
            users=list(self.w.pa),
            rpm=self.w.rate.limit if self.w.rate else None,
            docker_enabled=os.getenv("IOA_DOCKER") == "1" and self.mode == "model",
            docker_tools=list(workspace.TOOLS),
            running_containers=None,
        )

    async def inspect(self, params):
        if params.get("view") != self.view_id:
            raise ExperimentError("实验已切换，请重新打开")
        async with self.w.write_lock:
            if params.get("view") != self.view_id:
                raise ExperimentError("实验已切换，请重新打开")
            if params["kind"] == "social":
                if not self.w.config.get("social"):
                    raise ExperimentError("本实验未启用社区")
                return dict(view=self.view_id, **social.inspect(self.w.db, params))
            if params["kind"] != "report":
                return dict(view=self.view_id, **inspection.read(self.w.db, params))
            result = self.report()
            path = self.w.path
        # Never hold the dispatch lock during container inspection.
        if result["docker_enabled"]:
            result["running_containers"] = await asyncio.to_thread(
                workspace.live_containers, path
            )
        if result["view"] != self.view_id:
            raise ExperimentError("实验已切换，请重新打开")
        return result

    def control(self, data):
        op = data["op"]
        if data.get("view", self.view_id) != self.view_id:
            raise ExperimentError("其他页面已切换实验，请核对当前实验")
        if self.task and op in ("mode", "create", "select", "delete"):
            raise ExperimentError("请先结束正在运行的实验")
        if op == "create":
            self.select(None)
        elif op == "select":
            key = data.get("id")
            if not isinstance(key, str):
                raise ExperimentError("请选择实验")
            self.select(key)
        elif op == "delete":
            key = data.get("id")
            if not isinstance(key, str) or data.get("confirm") != key:
                raise ExperimentError("请确认要删除的实验 ID")
            self.delete(key)
        elif op == "mode" and not self.task:
            self.load(data["mode"])
        elif op == "node_model":
            if self.mode != "model" or data.get("view") != self.view_id:
                raise ExperimentError("请先选择模型实验")
            actor = data.get("node")
            model = data.get("value")
            if actor not in self.w.agents:
                raise ExperimentError("请选择有效的节点")
            self.assign_model([actor], model)
        elif op == "model_profile":
            if data.get("view") != self.view_id:
                raise ExperimentError("请重新打开模型配置")
            self.configure_model(data)
        elif op == "workers":
            if (
                self.mode != "model"
                or not self.defaults
                or data.get("view") != self.view_id
            ):
                raise ExperimentError("请先选择使用 Ray 的模型实验")
            pool = self.w.executors
            if self.task and (self.stop.is_set() or not pool):
                raise ExperimentError("实验正在启动或结束，请稍后再试")
            try:
                target = WorkerConfig(data.get("workers"), data.get("concurrency"))
            except ValueError as exc:
                raise ExperimentError(str(exc)) from exc
            target.record(self.w.db, "live" if pool else "idle")
            self.worker_config = target
            if pool:
                pool.configure(target)
        elif op == "rpm":
            if self.w.rate is None or data.get("view") != self.view_id:
                raise ExperimentError("请先选择模型实验")
            try:
                self.w.rate.set_limit(data.get("value"))
            except ValueError as exc:
                raise ExperimentError(
                    f"RPM 上限须为 10 至 {self.w.rate.maximum} 之间的 5 的倍数"
                ) from exc
        elif op == "start" and not self.task:
            if self.w.completed():
                if self.mode == "model":
                    raise ExperimentError("本实验已完成，请新建实验")
                self.w.close()
                self.elapsed["fixture"] = 0
                self.w = self.worlds["fixture"] = World(
                    None, self.demo_config, backend="fixture"
                )
            if self.mode == "model" and not self.ready():
                raise ExperimentError("请检查各节点的模型是否已启用并配置密钥")
            if self.w.publisher and os.getenv("IOA_DOCKER") != "1":
                raise ExperimentError(
                    "本实验需要 Docker 读取工作表，请启用 IOA_DOCKER=1"
                )
            decide = for_world(self.w)
            if self.mode == "model" and self.worker_config:
                self.worker_config.record(self.w.db, "start")
            if self.w.rate is not None:
                self.w.rate.start()
            self.stop = asyncio.Event()
            self.error = ""
            self.started = time.monotonic()
            self.task = asyncio.create_task(self.run(decide))
        elif op == "stop" and self.task:
            self.stop.set()
            if self.w.rate is not None:
                self.w.rate.stop()
        elif op in ("pause", "capacity"):
            name = data["node"]
            a = self.w.agents[name]
            if op == "pause" and isinstance(data["value"], bool):
                (self.w.paused.add if data["value"] else self.w.paused.discard)(name)
            elif (
                op == "capacity"
                and a["kind"] != "user"
                and type(data["value"]) is int
                and 1 <= data["value"] <= 32
            ):
                a["max_parallel_ips"] = data["value"]
            else:
                raise ValueError("节点设置无效")
            self.w.operations.wake()
        else:
            raise ValueError("当前状态无法执行该操作")

    def worker_state(self):
        if self.mode != "model" or not self.worker_config:
            return None
        pool = self.w.executors
        return dict(
            **self.worker_config.public(model_limit=self.w.model_limit),
            queue=self.w.operations.summary(),
            error=pool.error if pool else "",
            resizing=bool(pool and pool.adjusting),
        )

    def state(self, since):
        w = self.w
        db = w.db
        busy = Counter(k[0] for k in w.active)
        activity = w.activity.snapshot()
        waiting = dict(
            db.execute(
                "SELECT i.dst,count(*) FROM inbox i JOIN tasks t ON t.id=i.task WHERE t.finished=0 AND i.processed IS NULL GROUP BY i.dst"
            )
        )
        retries = defaultdict(list)
        for row in db.execute("""
            SELECT i.dst,f.msg,f.attempts,f.error FROM failures f
            JOIN inbox i ON f.msg=i.id JOIN tasks t ON t.id=i.task
            WHERE t.finished=0 AND i.processed IS NULL ORDER BY f.msg
        """):
            retries[row["dst"]].append(
                dict(msg=row["msg"], attempts=row["attempts"], error=row["error"])
            )
        progress = {r["owner"]: r for r in db.execute("SELECT * FROM agenda")}
        current = dict(db.execute("SELECT owner,request FROM tasks WHERE finished=0"))
        completed = dict(
            db.execute(
                "SELECT owner,count(*) FROM tasks WHERE finished=1 GROUP BY owner"
            )
        )
        awaiting = dict(
            db.execute(
                "SELECT agent,count(*) FROM consultations WHERE decision IS NULL GROUP BY agent"
            )
        )
        users_pending = w.users_pending()
        nodes = []
        for name, a in w.agents.items():
            node = dict(
                id=name,
                label=a.get("label", name),
                role=a["kind"],
                service_mode=a.get("service_mode", "organization")
                if a["kind"] == "public"
                else None,
                context_policy=w.context_policy(name) if name in w.ips else None,
                ip=w.ips.get(name),
                lan=w.directory.lan.get(name),
                gateway=w.directory.exits.get(w.directory.lan.get(name)),
                published=name in w.directory.services,
                contacts=w.contacts(name) if name in w.ips else [],
                delegating=db.execute(
                    "SELECT count(*) FROM delegates WHERE agent=? AND closed IS NULL",
                    (name,),
                ).fetchone()[0],
                owner=a.get("owner"),
                paused=name in w.paused,
                active=busy[name],
                activity=activity[name],
                last_tool=w.activity.last_tool.get(name),
                capacity=a["max_parallel_ips"] if name in w.ips else 1,
                owner_active=w.main_active(name) and a["kind"] == "personal",
                shared_memory=w.shared(name),
                awaiting_owner=awaiting.get(name, 0),
                remote_active=busy[name] - int(w.main_active(name)),
                queue=max(0, waiting.get(name, 0) - busy[name]),
                failed=len(retries[name]),
                retries=retries[name],
            )
            if name in w.initial_contacts:
                node["initial_contacts"] = sorted(w.initial_contacts[name])
            if name in progress:
                pos = progress[name]["position"]
                done = pos - int(name in current)
                if name in w.pa:
                    node.update(
                        agenda=w.publisher.agenda(name, w.plans[name], pos)
                        if w.publisher
                        else w.plans[name],
                        current=current.get(name),
                        done=completed.get(name, 0),
                    )
                else:
                    projects = a["projects"]
                    last = db.execute(
                        """SELECT json_extract(action,'$.text') FROM turns
                           WHERE actor=? AND owner=? AND json_extract(action,'$.to')='done'
                           ORDER BY seq DESC LIMIT 1""",
                        (name, name),
                    ).fetchone()
                    node["initiative"] = dict(
                        topics=[p["title"] for p in projects.values()],
                        current=projects[current[name]]["title"]
                        if name in current
                        else None,
                        next=projects[w.plans[name][pos % len(projects)]]["title"]
                        if users_pending
                        else None,
                        next_at=None if name in current else progress[name]["next_at"],
                        active=w.main_active(name),
                        done=done,
                        report=last[0] if last else None,
                    )
                    # Self-directed work does not consume an inbound request slot.
                    node["queue"] = max(
                        0,
                        db.execute(
                            "SELECT count(*) FROM inbox i JOIN tasks t ON t.id=i.task WHERE t.finished=0 AND i.dst=? AND i.processed IS NULL AND i.channel!='main'",
                            (name,),
                        ).fetchone()[0]
                        - node["remote_active"],
                    )
            if w.executors:
                node["remote_active"] = w.operations.external[name]
                for item in node["activity"]:
                    item["process_id"] = w.executors.pid(item["msg"])
            nodes.append(node)
        visible = " FROM inbox WHERE kind IN ('request','reply','dialogue','clarify','owner_query','decision')"
        fields = (
            "SELECT id,src,dst,body,created,task,kind,reply,exchange,sdk_id, (SELECT owner FROM tasks WHERE tasks.id=inbox.task) initiator"
            + visible
        )
        if since < 0:
            events = list(
                reversed(db.execute(fields + " ORDER BY id DESC LIMIT 60").fetchall())
            )
        else:
            events = db.execute(
                fields + " AND id>? ORDER BY id LIMIT 200", (since,)
            ).fetchall()
        graph = knowledge_clock.current(db) if self.mode == "model" else None
        metrics = None
        if self.mode == "model" and w.publisher and w.publisher.monitor:
            metrics = w.publisher.monitor.read(w.publisher)
            metrics["accuracy"] = self.accuracy.read(db) if self.accuracy else None
            # Show the scheduled opening day before launch without advancing the
            # publisher, releasing a task, or attaching a graph to old runs.
            graph = {
                "digest": w.publisher.graph,
                "day": metrics["day"],
                "composed": True,
                "initial": graph is None,
            }
        return dict(
            protocol="A2A 1.0",
            knowledge_graph=graph,
            study_metrics=metrics,
            worker_config=self.worker_state(),
            resources=self.monitor.last if self.mode == "model" else None,
            ray_workers=w.executors.stats() if w.executors else [],
            social_map=social.map_activity(db) if w.config.get("social") else None,
            social=db.execute(
                "SELECT coalesce(max(id),0) FROM social_actions"
            ).fetchone()[0]
            if w.config.get("social")
            else None,
            context_policy=w.config.get("context_policy", "peer"),
            mode=self.mode,
            experiment=self.model_id if self.mode == "model" else None,
            experiments=list(reversed(self.experiments.items.values())),
            models=self.models() if self.mode == "model" else {},
            default_model=self.w.config.get("model") or self.catalog.default(),
            docker_enabled=self.mode == "model" and os.getenv("IOA_DOCKER") == "1",
            rpm=w.rate.state() if w.rate is not None else None,
            key_pool_supported=True,
            profiles=self.catalog.profiles(
                self.models().values() if self.mode == "model" else ()
            ),
            ready=self.ready(),
            status=("stopping" if self.stop.is_set() else "running")
            if self.task
            else "idle",
            completed=not users_pending and not current,
            settling=not users_pending and bool(current),
            error=self.error,
            elapsed=int(
                self.elapsed[self.mode]
                + (time.monotonic() - self.started if self.started else 0)
            ),
            nodes=nodes,
            events=[
                dict(
                    {k: r[k] for k in r.keys() if k not in ("exchange", "sdk_id")},
                    **identifiers(r),
                    src_ip=w.directory.address(r["src"], r["dst"])
                    if r["kind"] in ("request", "reply")
                    else None,
                )
                for r in events
            ],
            messages=db.execute("SELECT count(*)" + visible).fetchone()[0],
        )

    async def request(self, data, since, view=None):
        previous = self.view_id
        if data is not None:
            if data.get("op") in ("rpm", "node_model", "model_profile", "workers"):
                async with self.w.write_lock:
                    self.control(data)
            else:
                self.control(data)
        if self.mode == "model" and self.worker_config:
            pool = self.w.executors
            await self.monitor.refresh(pool.pids if pool else ())
        if previous != self.view_id or (view is not None and view != self.view_id):
            since = -1
        return self.state(since)


async def main():
    p = argparse.ArgumentParser()
    worker_argument(p)
    p.add_argument("--directory", default="runs/dashboard")
    p.add_argument(
        "--config", type=Path, help="Use a custom network for demos and new experiments"
    )
    p.add_argument(
        "--scoring-source",
        action="append",
        type=Path,
        default=[],
        help="Additional offline directory for earlier experiments in the same registry",
    )
    p.add_argument("--port", type=int, default=18765)
    p.add_argument(
        "--ui-port",
        type=int,
        default=8766,
        help="Port serving the static dashboard (allowed browser origin)",
    )
    args = p.parse_args()
    os.umask(0o077)
    config = (
        json.loads(args.config.read_text()) if args.config else dashboard_scenario()
    )
    c = Controller(
        args.directory,
        config,
        catalog=Catalog.project(args.directory),
        offline=args.config.parent / "offline" if args.config else None,
        ray_workers=args.ray_workers,
        worker_concurrency=args.worker_concurrency,
    )
    c.scoring_sources.extend(args.scoring_source)
    await serve(c, args.port, args.ui_port)


async def serve(c, port, ui_port, end=None):
    loop = asyncio.get_running_loop()
    origin = f"http://127.0.0.1:{ui_port}"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_api(self):
            if (
                self.headers.get("Host") != f"127.0.0.1:{port}"
                or self.headers.get("Origin", origin) != origin
            ):
                self.send_error(403)
                return
            status = 200
            try:
                data = None
                if self.command == "OPTIONS":
                    result = {}
                else:
                    if (
                        self.command == "POST"
                        and self.path.split("?")[0] == "/control"
                        and self.headers.get_content_type() == "application/json"
                    ):
                        length = int(self.headers.get("Content-Length", 0))
                        if not 0 < length < 98304:
                            raise ValueError()
                        data = json.loads(self.rfile.read(length))
                        if not isinstance(data, dict):
                            raise ValueError()
                    elif self.command != "GET" or self.path.split("?")[0] not in (
                        "/state",
                        "/inspect",
                    ):
                        raise ValueError()
                    params = parse_qs(urlsplit(self.path).query)
                    since = int(params.get("since", [-1])[0])
                    view = params.get("view", [None])[0]
                    result = asyncio.run_coroutine_threadsafe(
                        c.inspect({k: v[0] for k, v in params.items()})
                        if urlsplit(self.path).path == "/inspect"
                        else c.request(data, since, view),
                        loop,
                    ).result(timeout=35)
            except ExperimentError as err:
                status = 409
                result = dict(error=str(err))
            except Exception:
                status = 400
                result = dict(error="操作未完成，请刷新状态后重试")
            raw = json.dumps(result, ensure_ascii=False).encode()
            self.send_response(status)
            for k, v in [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Cache-Control", "no-store"),
                ("Access-Control-Allow-Origin", origin),
                ("Access-Control-Allow-Headers", "content-type"),
                ("Access-Control-Allow-Methods", "POST, GET, OPTIONS"),
                ("Content-Length", str(len(raw))),
            ]:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_OPTIONS = handle_api

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if end is None:
        end = asyncio.Event()
        for sig in [signal.SIGTERM, signal.SIGINT]:
            loop.add_signal_handler(sig, end.set)
    print("API ready", server.server_address, flush=True)
    await end.wait()
    server.shutdown()
    server.server_close()
    if c.task:
        c.control({"op": "stop"})
        await c.task
    for w in c.worlds.values():
        w.close()


if __name__ == "__main__":
    asyncio.run(main())
