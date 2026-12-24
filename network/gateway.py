"""Single-client loopback endpoint for interoperating with standard A2A clients.

Isolated from the research DB. Only the offline public services are exposed.
"""

import argparse
import asyncio
import json
import os
import time
from pathlib import Path

import uvicorn
from a2a.utils.errors import InvalidParamsError

from .demo import fixture_driver
from .protocol import Endpoint, load
from .world import World


def scenario():
    config = json.loads(Path(__file__).with_name("venue_example.json").read_text())
    agents = {
        n: a
        for n, a in config["agents"].items()
        if a["kind"] == "agent" and not a.get("owner")
    }
    agents["local_client"] = dict(
        kind="agent", owner="local_user", identity="外部 A2A 客户端"
    )
    agents["local_user"] = dict(kind="user", identity="本机测试用户", agenda=[])
    return dict(
        agents=agents, harness="pi", demo_delegate=True, context_policy="caller"
    )


class Gateway(Endpoint):
    def __init__(self, w, receiver):
        super().__init__(w, "local_client", receiver)
        self.lock = asyncio.Lock()
        self.driver = fixture_driver(w.config)

    async def decide(self, v):
        # Only public agents run the demo. Local roles acknowledge delivery.
        if v["name"] == "local_client":
            return dict(to="local_user", text=v["event"]["body"]), {}
        if v["name"] == "local_user":
            return dict(to="done", text="客户端已收到"), {}
        return await self.driver(v)

    async def on_message_send(self, params, context):
        async with self.lock:
            if not params.message.message_id:
                raise InvalidParamsError("messageId required")
            # Drain interrupted work before starting the next HTTP call.
            await self.world.run(self.decide)
            with self.world.db:
                self.root = "external-" + params.message.message_id
                if self.world.db.execute(
                    "SELECT 1 FROM tasks WHERE id=?", (self.root,)
                ).fetchone():
                    raise InvalidParamsError("Duplicate messageId")
                self.world.db.execute(
                    "INSERT INTO tasks(id,owner,request,opened) VALUES(?,?,?,?)",
                    (self.root, "local_user", "A2A", time.time()),
                )
                job = await super().on_message_send(params, context)
            await self.world.run(self.decide)
            return load(self.world.db, job.id, self.caller, self.receiver)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=18766)
    p.add_argument("--agent", choices=("venue", "access", "supply"), default="venue")
    p.add_argument("--directory", type=Path, default=Path("runs/a2a"))
    args = p.parse_args()
    os.umask(0o077)
    path = args.directory / (args.agent + ".db")
    with World(path, None if path.exists() else scenario()) as world:
        app = Gateway(world, args.agent).app(f"http://127.0.0.1:{args.port}")
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
