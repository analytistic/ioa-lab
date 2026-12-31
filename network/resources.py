"""On-demand, rate-limited CPU and RSS snapshots for the local dashboard."""

import asyncio
import os
import time
from collections import defaultdict

import psutil


def read_counters(pids):
    # Only inspect the driver, the current experiment's actors and their local
    # children. Docker's VM and Ray services contribute to the host totals.
    cpu = psutil.cpu_times()._asdict()
    total = sum(t for k, t in cpu.items() if k not in ("guest", "guest_nice"))
    idle = cpu["idle"] + cpu.get("iowait", 0)
    memory = psutil.virtual_memory()
    children = defaultdict(list)
    if pids:
        for p in psutil.process_iter(["ppid"]):
            children[p.info["ppid"]].append(p.pid)
    snapshot = {}
    for root in (*pids, os.getpid()):
        pending = [root]
        while pending:
            pid = pending.pop()
            if pid in snapshot:
                continue
            try:
                p = psutil.Process(pid)
                with p.oneshot():
                    ticks = p.cpu_times()
                    snapshot[pid] = (
                        root,
                        p.create_time(),
                        ticks.user + ticks.system,
                        p.memory_info().rss,
                    )
                if root != os.getpid():
                    pending.extend(children[pid])
            except (psutil.Error, OSError):
                continue
    return time.monotonic(), total, idle, memory, snapshot


class ResourceMonitor:
    def __init__(self):
        self.previous = None
        self.last = None
        self.lock = asyncio.Lock()

    async def refresh(self, pids):
        async with self.lock:
            old = self.previous
            if old and time.monotonic() - old[0] < 1:
                return
            try:
                sample = await asyncio.to_thread(read_counters, tuple(pids))
            except (psutil.Error, OSError):
                self.last = None
                return
            now, total, idle, memory, snapshot = sample
            cpu = None
            if old and total > old[1]:
                cpu = round(100 * (1 - (idle - old[2]) / (total - old[1])), 1)
            processes = {}
            for pid, (root, created, ticks, rss) in snapshot.items():
                row = processes.setdefault(root, dict(rss=0, cpu=None))
                row["rss"] += rss
                previous = old[4].get(pid) if old else None
                if previous and previous[:2] == (root, created):
                    used = max(0, ticks - previous[2]) / (now - old[0])
                    row["cpu"] = round((row["cpu"] or 0) + 100 * used, 1)
            self.previous = sample
            self.last = dict(
                cpu=cpu,
                memory=memory.percent,
                total=memory.total,
                available=memory.available,
                driver=processes.pop(os.getpid(), None),
                workers=processes,
            )
