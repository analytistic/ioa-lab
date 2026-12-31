"""A2A raw Parts. Persist bytes in SDK tasks, only descriptors in model turns."""

import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import subprocess
import uuid
from pathlib import Path

from a2a.types import Part, Task

from . import workspace

LIMIT = 8 * 1024 * 1024
MAX_FILES = 8
TRANSFER = (Path(__file__).resolve().parents[1] / "sandbox" / "transfer.py").read_text()
MODES = ["text/plain", "text/csv", "application/json", "application/octet-stream"]


class AttachmentError(ValueError):
    pass


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS file_transfers(
            msg INTEGER, filename TEXT, bytes INTEGER, sha256 TEXT, media_type TEXT,
            PRIMARY KEY(msg,filename))""")
        db.execute("""CREATE TABLE IF NOT EXISTS file_workspaces(
            msg INTEGER PRIMARY KEY, principal TEXT NOT NULL)""")


def enabled(world, name):
    return (
        world.path is not None
        and os.getenv("IOA_DOCKER") == "1"
        and name in world.ips
        and world.agents[name].get("workspace", True)
    )


def relative(path):
    if not isinstance(path, str):
        raise AttachmentError("Expected a workspace filename")
    path = path.removeprefix("/workspace/")
    if (
        len(path.encode()) > 800
        or any(ord(c) < 32 or c == "\\" for c in path)
        or any(
            part in {"", ".", ".."} or len(part.encode()) > 240
            for part in path.split("/")
        )
    ):
        raise AttachmentError("Invalid workspace path")
    return path


def validate(parts):
    if len(parts) > MAX_FILES or sum(len(p.raw) for p in parts) > LIMIT:
        raise AttachmentError("Message file limit exceeded")
    names = set()
    for p in parts:
        relative(p.filename)
        if not p.HasField("raw") or "/" in p.filename or p.filename.casefold() in names:
            raise AttachmentError("Invalid or duplicate attachment")
        names.add(p.filename.casefold())


def register(db, msg, parts):
    validate(parts)
    for part in parts:
        db.execute(
            "INSERT INTO file_transfers VALUES(?,?,?,?,?)",
            (
                msg,
                part.filename,
                len(part.raw),
                hashlib.sha256(part.raw).hexdigest(),
                part.media_type,
            ),
        )


def received(db, m):
    return [
        {
            "message": mid,
            "sender": sender,
            "path": f"/workspace/inbox/{mid}/{filename}",
            "bytes": size,
            "sha256": digest,
        }
        for mid, sender, filename, size, digest in db.execute(
            """SELECT i.id,i.src,f.filename,f.bytes,f.sha256 FROM inbox i
               JOIN file_transfers f ON f.msg=i.id
               WHERE i.task=? AND i.dst=? AND coalesce(i.thread,i.channel)=?
                 AND (i.processed IS NOT NULL OR i.id=?)
               ORDER BY i.id DESC,f.filename LIMIT 32""",
            (m["task"], m["dst"], m["thread"] or m["channel"], m["id"]),
        )
    ]


def transfer(namespace, view, payload):
    name = "ioa-transfer-" + uuid.uuid4().hex
    cmd = [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "--name",
        name,
        "-i",
        "--network=none",
        "--label",
        workspace.container_label(namespace),
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=256m",
        "--cpus=1",
        "--pids-limit=16",
        "--mount",
        f"type=volume,src={workspace.volume(namespace, view)},dst=/workspace",
        "--entrypoint",
        "python",
        workspace.IMAGE,
        "-I",
        "-B",
        "-c",
        TRANSFER,
    ]
    try:
        p = subprocess.run(
            cmd,
            input=json.dumps(payload).encode(),
            capture_output=True,
            timeout=30,
            check=True,
        )
    except subprocess.TimeoutExpired as exc:
        subprocess.run(
            ["docker", "rm", "-f", name], capture_output=True, timeout=8, check=False
        )
        raise AttachmentError("Workspace transfer timed out") from exc
    except subprocess.CalledProcessError as exc:
        raise AttachmentError("Check the file path, size and permissions") from exc
    return json.loads(p.stdout)


async def io(world, view, payload):
    if not enabled(world, view["name"]):
        raise AttachmentError("This workspace is unavailable")
    # Track even an interrupted file-only operation for scoped experiment cleanup.
    principal = {k: view[k] for k in ("name", "role", "service_mode") if k in view}
    principal["event"] = {"kind": view["event"]["kind"]}
    if "session" in view:
        principal["session"] = {
            k: view["session"][k]
            for k in ("ip", "contextId", "peer")
            if k in view["session"]
        }
    if "original_request" in view:
        principal["original_request"] = {}
    async with world.write_lock:
        with world.db:
            world.db.execute(
                "INSERT OR IGNORE INTO file_workspaces VALUES(?,?)",
                (view["event"]["id"], json.dumps(principal)),
            )
    async with world.operations.sandbox(view):
        return await asyncio.to_thread(transfer, str(world.path), view, payload)


async def store(world, view, folder, parts):
    validate(parts)
    await io(
        world,
        view,
        {
            "write": {
                relative(f"{folder}/{p.filename}"): base64.b64encode(p.raw).decode(
                    "ascii"
                )
                for p in parts
            }
        },
    )


async def receive(world, view):
    event = view["event"]
    current = [x for x in view.get("received_files", []) if x["message"] == event["id"]]
    if not current:
        return
    request = event["id"] if event["kind"] == "request" else event["reply"]
    raw = world.db.execute(
        "SELECT sdk_task FROM inbox WHERE id=? AND kind='request'", (request,)
    ).fetchone()[0]
    job = Task.FromString(raw)
    items = job.history if event["kind"] == "request" else job.artifacts
    parts = [p for item in items for p in item.parts if p.HasField("raw")]
    if {p.filename: hashlib.sha256(p.raw).hexdigest() for p in parts} != {
        x["path"].rsplit("/", 1)[1]: x["sha256"] for x in current
    }:
        raise AttachmentError("Attachment integrity check failed")
    await store(world, view, f"inbox/{event['id']}", parts)


async def collect(world, view, action):
    paths = action["attachments"]
    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= MAX_FILES
        or not enabled(world, action["to"])
    ):
        raise AttachmentError("Expected workspace files and an agent destination")
    paths = [relative(p) for p in paths]
    parts = [
        Part(
            filename=p.rsplit("/", 1)[-1],
            raw=b"",
            media_type=mimetypes.guess_type(p)[0] or "application/octet-stream",
        )
        for p in paths
    ]
    validate(parts)
    data = await io(world, view, {"read": paths, "limit": LIMIT})
    for p, encoded in zip(parts, data, strict=True):
        p.raw = base64.b64decode(encoded, validate=True)
    validate(parts)
    return parts
