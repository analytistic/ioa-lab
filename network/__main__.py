import argparse
import asyncio
import json
import os
import signal
import sqlite3
from contextlib import closing
from pathlib import Path

from transport import configured

from .drivers import for_world
from .routing import context_id
from .world import World


def connect(path):
    if not path.is_file():
        raise FileNotFoundError(path)
    return sqlite3.connect(path)


def status(db):
    print(
        "可见范围、驱动",
        tuple(db.execute("SELECT visibility,backend FROM settings").fetchone()),
    )
    for row in db.execute(
        "SELECT owner,count(*),sum(finished) FROM tasks GROUP BY owner"
    ):
        print(row[0], "已发起", row[1], "已完成", row[2])
    print(
        "未处理",
        db.execute("SELECT count(*) FROM inbox WHERE processed IS NULL").fetchone()[0],
        "待投递任务",
        db.execute("SELECT count(*) FROM incoming").fetchone()[0],
        "待重试",
        db.execute("SELECT count(*) FROM failures").fetchone()[0],
    )
    for row in db.execute(
        "SELECT i.id,i.task,i.src,i.dst,t.seq FROM inbox i LEFT JOIN turns t ON i.processed=t.seq ORDER BY i.id DESC LIMIT 8"
    ):
        print(*row)


async def serve(a):
    config = None if a.cmd == "resume" else json.loads(a.config.read_text())
    opts = {} if config is None else dict(visibility=a.visibility, backend=a.backend)
    if config is not None and a.backend == "model" and not configured():
        raise SystemExit("请先通过环境变量提供 IOA_BASE_URL、IOA_API_KEY、IOA_MODEL。")
    with World(a.db, config, **opts) as w:
        if w.backend == "model" and not configured():
            raise SystemExit("请设置 IOA_BASE_URL、IOA_API_KEY、IOA_MODEL")
        decide = for_world(w)
        stop = asyncio.Event()

        def drain():
            if not stop.is_set():
                print("停止接新消息，等待已发出的调用结束。", flush=True)
            stop.set()

        loop = asyncio.get_running_loop()
        for s in [signal.SIGINT, signal.SIGTERM]:
            loop.add_signal_handler(s, drain)
        print("运行中", a.db, w.backend, w.visibility, "Ctrl+C 停止", flush=True)
        try:
            await w.run(decide, a.limit, a.workers, not a.once, stop)
        finally:
            status(w.db)


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ["start", "resume", "status", "add", "snapshot", "log", "memory"]:
        s = sub.add_parser(name)
        s.add_argument("db", type=Path)
        if name == "start":
            s.add_argument(
                "--config", type=Path, default=Path(__file__).with_name("world.json")
            )
            s.add_argument(
                "--visibility", choices=["private", "shared"], default="private"
            )
            s.add_argument("--backend", choices=["fixture", "model"], required=True)
        if name in ("start", "resume"):
            s.add_argument("--limit", type=int)
            s.add_argument("--workers", type=int, default=8)
            s.add_argument("--once", action="store_true", help="只运行一轮清单")
        if name == "add":
            s.add_argument("user")
            s.add_argument("request")
        if name in ("log", "memory"):
            s.add_argument("--actor")
        if name == "snapshot":
            s.add_argument("output", type=Path)
    a = p.parse_args()
    if a.cmd in ("start", "resume"):
        asyncio.run(serve(a))
        return
    with closing(connect(a.db)) as db:
        if a.cmd == "status":
            status(db)
        if a.cmd == "memory":
            db.row_factory = sqlite3.Row
            by_ip = dict(db.execute("SELECT ip,name FROM nodes"))
            for table in ("sessions", "memories"):
                for row in db.execute(
                    f"SELECT * FROM {table} WHERE (? IS NULL OR actor=?)",
                    (a.actor, a.actor),
                ):
                    scope = row["ip" if table == "sessions" else "scope"]
                    caller = by_ip.get(scope)
                    key = (
                        scope
                        if not caller and scope not in ("main", "*")
                        else (
                            context_id(row["actor"], caller)
                            if scope == "main" or caller
                            else None
                        )
                    )
                    print(
                        json.dumps(
                            dict(table=table, contextId=key, **dict(row)),
                            ensure_ascii=False,
                        )
                    )
        if a.cmd == "log":
            db.row_factory = sqlite3.Row
            for row in db.execute(
                "SELECT * FROM turns WHERE (? IS NULL OR actor=?) ORDER BY seq",
                (a.actor, a.actor),
            ):
                record = dict(row)
                for key in ["inputs", "action", "usage"]:
                    record[key] = json.loads(record[key])
                print(json.dumps(record, ensure_ascii=False))
        if a.cmd == "snapshot":
            a.output.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(a.output)) as dest:
                db.backup(dest)
        if a.cmd == "add":
            if (
                not a.request.strip()
                or not db.execute(
                    "SELECT 1 FROM agenda WHERE owner=?", (a.user,)
                ).fetchone()
            ):
                p.error("无效用户或空任务")
            with db:
                db.execute(
                    "INSERT INTO incoming(owner,request) VALUES(?,?)",
                    (a.user, a.request),
                )


if __name__ == "__main__":
    main()
