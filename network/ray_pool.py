"""Local async Ray actors for I/O. Session ordering and experiment state stay in World."""

import asyncio
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from transport import RateLimited

from . import research, workspace
from .models import Catalog
from .worker_config import (
    MAX_CONCURRENCY,
    MODEL_SLOTS,
    SANDBOX_SLOTS,
    WorkerConfig,
)


class SandboxOutcomeUnknown(Exception):
    """Stop the run instead of automatically replaying a possibly committed write."""


def workspace_scope(view):
    scope = {k: view[k] for k in ("name", "role", "service_mode") if k in view}
    scope["session"] = {
        k: view["session"][k]
        for k in ("ip", "peer", "contextId")
        if k in view["session"]
    }
    scope["event"] = {"kind": view["event"]["kind"]}
    if "original_request" in view:
        scope["original_request"] = True
    inputs = view.get("work_order", {}).get("inputs")
    if inputs and workspace.owner_channel(view):
        scope["work_order"] = {"inputs": inputs}
    return scope


def read_profile(path, model, snapshot):
    # Never put API keys in Ray task arguments, results, or the object store.
    if snapshot is None:
        return None
    path = Path(path)
    profile = Catalog(path.parent, env_path=path).get(model, snapshot.get("slot", ""))
    if not profile.enabled or profile.public() != snapshot:
        raise ValueError("Model profile changed before dispatch")
    return profile


class ExecutionWorker:
    """One event loop multiplexes operations from unrelated agents and sessions."""

    def __init__(self, env_path):
        self.env_path = env_path
        self.sync_models = ThreadPoolExecutor(max_workers=MODEL_SLOTS)
        self.sandboxes = ThreadPoolExecutor(max_workers=SANDBOX_SLOTS)

    async def ready(self):
        return os.getpid()

    async def model(self, adapter, model, messages, snapshot):
        from harness import async_pi, generate

        loop = asyncio.get_running_loop()
        capture = {}
        try:
            profile = await loop.run_in_executor(
                self.sync_models, read_profile, self.env_path, model, snapshot
            )
            if adapter == "pi":
                result = await async_pi(model, messages, profile, capture)
            else:
                result = await loop.run_in_executor(
                    self.sync_models,
                    partial(
                        generate,
                        adapter,
                        model,
                        messages,
                        capture=capture,
                        profile=profile,
                    ),
                )
            return dict(pid=os.getpid(), result=result, capture=capture)
        except Exception as exc:
            return failure(exc, capture)

    async def sandbox(self, namespace, view, tool, text):
        run = research.web if tool in workspace.WEB else workspace.run
        try:
            result = await asyncio.get_running_loop().run_in_executor(
                self.sandboxes, run, namespace, view, tool, text
            )
            return dict(pid=os.getpid(), result=result)
        except Exception as exc:
            return failure(exc)


def failure(exc, capture=None):
    # Keep raw exception messages, environment and request arguments out of Ray logs.
    out = dict(pid=os.getpid(), error=type(exc).__name__, capture=capture or {})
    if isinstance(exc, RateLimited):
        out["retry_after"] = exc.retry_after
    return out


def unpack(answer, capture):
    if capture is not None:
        capture.update(answer.get("capture", {}))
    if not answer.get("error"):
        return answer["result"]
    from harness import AdapterFailure, IncompleteGeneration

    error = answer["error"]
    if error == "RateLimited":
        raise RateLimited(retry_after=answer["retry_after"])
    if error == "JSONDecodeError":
        raise json.JSONDecodeError("Invalid model response", "", 0)
    cls = {
        "ValueError": ValueError,
        "AdapterFailure": AdapterFailure,
        "IncompleteGeneration": IncompleteGeneration,
        "TimeoutError": TimeoutError,
    }.get(error, RuntimeError)
    raise cls("Worker operation failed")


_init_lock = threading.Lock()
_local_runtime = None
# Ray on Linux ties child processes to the thread that launched them. An
# asyncio loop owns its default executor and shuts it down when the loop
# closes. Keep the Ray bootstrap thread alive across loops in this process.
_runtime_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ioa-ray-init")


def runtime():
    """One private local Ray runtime per dashboard process, shared by paired runs."""
    global _local_runtime
    with _init_lock:
        os.environ.setdefault("RAY_USAGE_STATS_ENABLED", "0")
        import ray

        if not ray.is_initialized():
            _local_runtime = ray.init(
                address="local",
                _node_ip_address="127.0.0.1",
                include_dashboard=False,
                num_cpus=1,
                object_store_memory=128 * 1024**2,
                log_to_driver=False,
                logging_level="ERROR",
            )
        elif _local_runtime is None:
            raise RuntimeError("ioA requires a private local Ray runtime")
        return ray


async def _get_runtime():
    return await asyncio.get_running_loop().run_in_executor(_runtime_executor, runtime)


@dataclass(eq=False)
class Worker:
    handle: object
    pid: int
    active: int = 0
    sandbox: int = 0


@dataclass
class Reservation:
    worker: Worker
    sandbox: bool
    sent: bool = False


class RayPool:
    """The driver assigns a worker before recording a request or consuming RPM."""

    def __init__(self, size, env_path=None, *, concurrency=MAX_CONCURRENCY, wake=None):
        self.target = WorkerConfig(size, concurrency)
        self.path = str(env_path) if env_path else None
        self.workers = []
        self.next = 0
        self.reservations = {}
        self.changed = asyncio.Event()
        self.wake = wake
        self.resizing = None
        self.error = ""
        self.closed = False

    @property
    def pids(self):
        return [w.pid for w in self.workers]

    @property
    def handles(self):
        return [w.handle for w in self.workers]

    @property
    def load(self):
        return [w.active for w in self.workers]

    async def start(self):
        if self.workers:
            raise RuntimeError("Worker pool already started")
        self.closed = False
        self.error = ""
        self.ray = await _get_runtime()
        self.actor = self.ray.remote(
            num_cpus=0,
            max_concurrency=MAX_CONCURRENCY + 1,
            max_restarts=-1,
            max_task_retries=0,
        )(ExecutionWorker)
        try:
            await self._grow(self.target.workers)
        except BaseException:
            await self.close()
            raise
        return self

    async def _kill(self, handles):
        for handle in handles:
            await asyncio.to_thread(self.ray.kill, handle, no_restart=True)

    async def _grow(self, count):
        # No traffic goes to an actor until it has answered its ready probe.
        handles = []
        try:
            for _ in range(count):
                handles.append(self.actor.remote(self.path))
            async with asyncio.timeout(60):
                pids = await asyncio.gather(*(h.ready.remote() for h in handles))
        except BaseException:
            await self._kill(handles)
            raise
        self.workers.extend(Worker(h, pid) for h, pid in zip(handles, pids))
        self._notify()

    def _notify(self):
        self.changed.set()
        if self.wake:
            self.wake()

    def configure(self, target: WorkerConfig):
        if self.closed:
            raise RuntimeError("Worker pool is closed")
        self.target = target
        self.error = ""
        self._notify()
        self._schedule()

    def _schedule(self):
        if not (self.closed or self.resizing or self.error) and self.adjusting:
            self.resizing = asyncio.create_task(self._reconcile())

    async def _reconcile(self):
        try:
            while not self.closed:
                wanted = self.target.workers
                if len(self.workers) < wanted:
                    await self._grow(min(8, wanted - len(self.workers)))
                    continue
                # A retiring actor stays addressable by all its existing calls.
                idle = [w for w in self.workers[wanted:] if not w.active]
                if not idle:
                    return
                for w in idle:
                    self.workers.remove(w)
                await self._kill([w.handle for w in idle])
        except Exception as exc:
            self.error = type(exc).__name__
        finally:
            self.resizing = None

    async def close(self):
        self.closed = True
        self.changed.set()
        if self.resizing:
            await self.resizing
        await self._kill(self.handles)
        self.workers.clear()

    def stats(self):
        return [
            dict(
                pid=w.pid,
                active=w.active,
                sandbox=w.sandbox,
                draining=i >= self.target.workers,
            )
            for i, w in enumerate(self.workers)
        ]

    @property
    def adjusting(self):
        return self.resizing is not None or len(self.workers) != self.target.workers

    def pid(self, msg):
        slot = self.reservations.get(msg)
        return slot.worker.pid if slot and slot.sent else None

    def available(self):
        return not self.closed and any(
            w.active < self.target.concurrency
            for w in self.workers[: self.target.workers]
        )

    def reserve(self, msg, sandbox):
        if msg in self.reservations or not self.available():
            raise RuntimeError("Invalid worker reservation")
        live = self.workers[: self.target.workers]
        i = min(
            range(len(live)),
            key=lambda j: (live[j].active, (j - self.next) % len(live)),
        )
        self.next = (i + 1) % len(live)
        worker = live[i]
        worker.active += 1
        worker.sandbox += int(sandbox)
        self.reservations[msg] = Reservation(worker, sandbox)

    def release(self, msg):
        slot = self.reservations.pop(msg)
        worker = slot.worker
        worker.active -= 1
        worker.sandbox -= int(slot.sandbox)
        self._notify()
        if not worker.active and len(self.workers) > self.target.workers:
            self._schedule()

    async def call(self, view, op, *args, capture=None):
        msg = view["event"]["id"]
        # A World must always reserve before dispatch. Only direct probes and
        # benchmarks without a scheduler may claim a position here.
        standalone = self.wake is None and msg not in self.reservations
        if standalone:
            while not self.available():
                if self.closed or not self.workers:
                    raise RuntimeError("Worker pool is not ready")
                self.changed.clear()
                await self.changed.wait()
            self.reserve(msg, op == "sandbox")
        slot = self.reservations.get(msg)
        if not slot or slot.sent or slot.sandbox != (op == "sandbox"):
            raise RuntimeError("Missing or already used worker reservation")
        slot.sent = True
        worker = slot.worker
        try:
            async with asyncio.timeout(215 if op == "model" else 65):
                result = await getattr(worker.handle, op).remote(*args)
            worker.pid = result["pid"]
        except (TimeoutError, self.ray.exceptions.RayError) as exc:
            if isinstance(exc, TimeoutError):
                await asyncio.to_thread(self.ray.kill, worker.handle, no_restart=False)
            if op == "sandbox":
                raise SandboxOutcomeUnknown(
                    "Worker lost during sandbox execution"
                ) from None
            raise RuntimeError("Ray worker unavailable") from None
        finally:
            if standalone:
                self.release(msg)
        return unpack(result, capture)

    async def generate(self, view, adapter, model, messages, profile, capture):
        return await self.call(
            view,
            "model",
            adapter,
            model,
            messages,
            profile.public() if profile else None,
            capture=capture,
        )

    async def sandbox(self, view, namespace, tool, text):
        return await self.call(
            view, "sandbox", namespace, workspace_scope(view), tool, text
        )
