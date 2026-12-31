"""Local I/O scheduling probe. No network traffic, model calls or experiment files."""

import asyncio
import os
import statistics
import time
from unittest.mock import patch

from network.ray_pool import ExecutionWorker, RayPool
from network.worker_config import MAX_CONCURRENCY, MODEL_SLOTS


class Probe(ExecutionWorker):
    async def model(self, node, wait):
        await asyncio.sleep(wait)
        return dict(pid=os.getpid(), result=(node, id(asyncio.get_running_loop())))


async def measure(pool, count):
    slots = asyncio.Semaphore(MODEL_SLOTS)
    loops = set()

    async def issue(i):
        async with slots:
            name = f"agent_{i}"
            view = {"name": name, "event": {"id": i}}
            node, loop_id = await pool.call(view, "model", name, 0.05)
            assert node == name
            loops.add(loop_id)

    start = time.monotonic()
    await asyncio.gather(*(issue(i) for i in range(count)))
    assert not pool.reservations and not any(pool.load)
    return time.monotonic() - start


async def main():
    for workers in (1, 4, 8):
        with patch("network.ray_pool.ExecutionWorker", Probe):
            pool = await RayPool(
                workers, concurrency=MAX_CONCURRENCY // workers
            ).start()
        try:
            await measure(pool, 48)
            for count in (100, 1000):
                trials = [await measure(pool, count) for _ in range(3)]
                print(
                    f"workers={workers} nodes={count} sleep=50ms concurrency={MODEL_SLOTS} "
                    f"median={statistics.median(trials):.3f}s trials="
                    + ",".join(f"{v:.3f}" for v in trials),
                    flush=True,
                )
        finally:
            await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
