"""Optional, disposable Docker processes with durable per-principal volumes."""

import hashlib
import json
import shutil
import subprocess
import uuid

IMAGE = "ioa-workspace:local"
CODE = ("python", "shell")
WEB = ("web_search", "web_read")
TOOLS = CODE + WEB


def check():
    if not shutil.which("docker"):
        raise RuntimeError("Docker CLI not found")
    subprocess.run(
        ["docker", "image", "inspect", IMAGE],
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=15,
    )


def context_key(namespace, view):
    if view["role"] not in ("personal", "public"):
        raise ValueError("No agent workspace")
    if owner_channel(view):
        scope = "own"
    else:
        session = view["session"]
        scope = session["ip"]
        if not scope:
            raise ValueError("Missing session IP")
        if session.get("contextId") and "/from/" not in session["contextId"]:
            scope = session["contextId"]
        elif session.get("peer"):
            scope = [scope, session["peer"]]
    key = json.dumps([namespace, view["name"], scope]).encode()
    return hashlib.sha256(key).hexdigest()[:32]


def shared_files(view):
    return view["role"] == "public" and view.get("service_mode") == "individual"


def owner_channel(view):
    return (
        view["role"] == "personal"
        and "original_request" not in view
        and view["event"]["kind"] not in ("request", "decision")
    )


def volume(namespace, view):
    if shared_files(view):
        # Separate naming avoids reusing any old per-contact volume.
        key = json.dumps([namespace, view["name"]]).encode()
        return "ioa-work-agent-" + hashlib.sha256(key).hexdigest()[:32]
    return "ioa-work-" + context_key(namespace, view)


def container_label(namespace):
    return "ioa.experiment=" + hashlib.sha256(str(namespace).encode()).hexdigest()[:24]


def live_containers(namespace):
    try:
        result = subprocess.run(
            ["docker", "ps", "-q", "--filter", "label=" + container_label(namespace)],
            timeout=3,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return len(result.stdout.splitlines())


def run(namespace, view, tool, source):
    if tool not in TOOLS or len(source.encode()) > 32768:
        raise ValueError("Invalid tool call")
    online = tool in WEB
    vol = None if online else volume(namespace, view)
    name = "ioa-" + uuid.uuid4().hex
    cmd = [
        "docker",
        "run",
        "--pull=never",
        "--label",
        container_label(namespace),
        "--name",
        name,
        "--rm",
        "-i",
        "--network=bridge" if online else "--network=none",
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=256m",
        "--cpus=1",
        "--pids-limit=48",
        "--ulimit",
        "fsize=16777216:16777216",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
    ]
    if online:
        cmd.extend(["--entrypoint", "python", IMAGE, "-I", "-B", "/opt/web.py"])
    else:
        cmd.extend(["--mount", f"type=volume,src={vol},dst=/workspace", IMAGE])
    try:
        p = subprocess.run(
            cmd,
            input=json.dumps(dict(tool=tool, source=source)),
            capture_output=True,
            text=True,
            timeout=25,
            check=True,
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=8)
        if online:
            return dict(error="Web request timed out")
        raise
    return dict(volume=vol, **json.loads(p.stdout))
