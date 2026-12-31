"""Transient dashboard state, never included in an agent's view or its memory."""

import time
from collections import defaultdict


class Activity:
    def __init__(self):
        self.live = {}
        # Synchronous tools can finish entirely between dashboard polls.
        self.last_tool = {}

    def start(self, message, view, backend, *, queued=False):
        actor = message["dst"]
        # Local = 0, queued external = -1, executing external = 1..capacity.
        slot = 0 if message["channel"] == "main" else -1
        msg = message["id"]
        self.live[msg] = dict(
            actor=actor,
            msg=msg,
            slot=slot,
            peer=(view.get("original_request") or {}).get("src"),
        )
        if slot == -1 and not queued:
            self.claim(msg)
        self.phase(msg, "demo" if backend == "fixture" else "preparing")

    def claim(self, msg):
        row = self.live.get(msg)
        if row and row["slot"] < 0:
            used = {r["slot"] for r in self.live.values() if r["actor"] == row["actor"]}
            slot = 1
            while slot in used:
                slot += 1
            row["slot"] = slot

    def release(self, msg):
        row = self.live.get(msg)
        if row and row["slot"] > 0:
            row["slot"] = -1

    def phase(self, msg, phase, tool=None):
        if msg in self.live:
            self.live[msg].update(phase=phase, tool=tool, started=time.monotonic())

    def completed_tool(self, actor, msg, tool):
        self.last_tool[actor] = dict(msg=msg, tool=tool, at=time.time())

    def finish(self, msg):
        self.live.pop(msg, None)

    def snapshot(self):
        now = time.monotonic()
        nodes = defaultdict(list)
        for r in sorted(self.live.values(), key=lambda row: row["slot"]):
            nodes[r["actor"]].append(
                dict(
                    msg=r["msg"],
                    slot=r["slot"],
                    peer=r["peer"],
                    phase=r["phase"],
                    tool=r["tool"],
                    seconds=int(now - r["started"]),
                    model=r.get("model") if r["phase"] == "infer" else None,
                )
            )
        return nodes
