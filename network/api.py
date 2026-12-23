"""Loopback control API. No frontend assets or browser dependencies."""

import argparse
import asyncio
import json
import os
import random
import signal
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from transport import configured

from .drivers import for_world
from .routing import identifiers
from .world import World


class Controller:
    def __init__(self, directory, config):
        self.directory = Path(directory)
        self.config = config
        self.worlds = {}
        self.mode = "fixture"
        self.task = None
        self.error = ""
        self.started = None
        self.elapsed = Counter()
        self.load(self.mode)

    def load(self, mode):
        if mode not in ("fixture", "model"):
            raise ValueError("模式无效")
        if mode not in self.worlds:
            path = self.directory / (mode + ".db")
            self.worlds[mode] = World(
                path, None if path.exists() else self.config, backend=mode
            )
        self.mode = mode
        self.w = self.worlds[mode]
        self.error = ""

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
            await self.w.run(turn, workers=48, continuous=True, stop=self.stop)
        except Exception as e:
            self.error = type(e).__name__
        finally:
            self.elapsed[self.mode] += time.monotonic() - self.started
            self.started = None
            self.task = None

    def control(self, data):
        op = data["op"]
        if op == "mode" and not self.task:
            self.load(data["mode"])
        elif op == "start" and not self.task:
            if self.mode == "model" and not configured():
                raise ValueError("Model is not configured")
            decide = for_world(self.w)
            self.stop = asyncio.Event()
            self.error = ""
            self.started = time.monotonic()
            self.task = asyncio.create_task(self.run(decide))
        elif op == "stop" and self.task:
            self.stop.set()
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
        else:
            raise ValueError("当前状态无法执行该操作")

    def state(self, since):
        w = self.w
        db = w.db
        busy = Counter(k[0] for k in w.active)
        waiting = dict(
            db.execute(
                "SELECT dst,count(*) FROM inbox WHERE processed IS NULL GROUP BY dst"
            )
        )
        failures = dict(
            db.execute(
                "SELECT dst,count(*) FROM failures JOIN inbox ON msg=id GROUP BY dst"
            )
        )
        progress = dict(db.execute("SELECT owner,position FROM agenda"))
        current = dict(db.execute("SELECT owner,request FROM tasks WHERE finished=0"))
        awaiting = dict(
            db.execute(
                "SELECT agent,count(*) FROM consultations WHERE decision IS NULL GROUP BY agent"
            )
        )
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
                contacts=w.directory.contacts(name) if name in w.ips else [],
                delegating=db.execute(
                    "SELECT count(*) FROM delegates WHERE agent=? AND closed IS NULL",
                    (name,),
                ).fetchone()[0],
                owner=a.get("owner"),
                paused=name in w.paused,
                active=busy[name],
                capacity=a["max_parallel_ips"] if name in w.ips else 1,
                owner_active=(name, "main") in w.active and name in w.ips,
                shared_memory=w.shared(name),
                awaiting_owner=awaiting.get(name, 0),
                remote_active=busy[name] - int((name, "main") in w.active),
                queue=max(0, waiting.get(name, 0) - busy[name]),
                failed=failures.get(name, 0),
            )
            if name in progress:
                node.update(
                    agenda=a["agenda"],
                    current=current.get(name),
                    done=progress[name] - int(name in current),
                )
            nodes.append(node)
        visible = " FROM inbox WHERE kind IN ('request','reply','dialogue','clarify','owner_query','decision')"
        fields = (
            "SELECT id,src,dst,body,created,task,kind,reply,exchange,sdk_id" + visible
        )
        if since < 0:
            events = list(
                reversed(db.execute(fields + " ORDER BY id DESC LIMIT 60").fetchall())
            )
        else:
            events = db.execute(
                fields + " AND id>? ORDER BY id LIMIT 200", (since,)
            ).fetchall()
        return dict(
            protocol="A2A 1.0",
            context_policy=w.config.get("context_policy", "peer"),
            mode=self.mode,
            ready=configured(),
            status=("stopping" if self.stop.is_set() else "running")
            if self.task
            else "idle",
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

    async def request(self, data, since):
        if data is not None:
            self.control(data)
        return self.state(since)


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--directory", default="runs/dashboard")
    p.add_argument(
        "--config", type=Path, default=Path(__file__).with_name("console.json")
    )
    p.add_argument("--port", type=int, default=18765)
    args = p.parse_args()
    os.umask(0o077)
    loop = asyncio.get_running_loop()
    c = Controller(args.directory, json.loads(args.config.read_text()))
    origin = "http://127.0.0.1:8766"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle_api(self):
            if (
                self.headers.get("Host") != f"127.0.0.1:{args.port}"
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
                        if not 0 < length < 8192:
                            raise ValueError()
                        data = json.loads(self.rfile.read(length))
                        if not isinstance(data, dict):
                            raise ValueError()
                    elif self.command != "GET" or self.path.split("?")[0] != "/state":
                        raise ValueError()
                    since = int(self.path.partition("?since=")[2] or -1)
                    result = asyncio.run_coroutine_threadsafe(
                        c.request(data, since), loop
                    ).result(timeout=8)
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

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    end = asyncio.Event()
    for sig in [signal.SIGTERM, signal.SIGINT]:
        loop.add_signal_handler(sig, end.set)
    print("API ready", server.server_address, flush=True)
    await end.wait()
    server.shutdown()
    server.server_close()
    if c.task:
        c.stop.set()
        await c.task
    for w in c.worlds.values():
        w.close()


if __name__ == "__main__":
    asyncio.run(main())
