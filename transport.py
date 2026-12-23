"""Use system curl's TLS stack. Send credentials through stdin, never argv."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent


def endpoint():
    base = os.getenv("IOA_BASE_URL", "").strip().rstrip("/")
    u = urlsplit(base)
    if (
        not u.hostname
        or u.username
        or u.password
        or u.query
        or u.fragment
        or (
            u.scheme != "https"
            and not (
                u.scheme == "http" and u.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        )
    ):
        raise ValueError("IOA_BASE_URL must be HTTPS or loopback HTTP")
    return base


def configured():
    try:
        endpoint()
    except ValueError:
        return False
    return bool(
        os.getenv("IOA_API_KEY", "").strip()
        and os.getenv("IOA_MODEL", "").strip()
        and shutil.which("curl")
    )


def complete(data):
    key = os.getenv("IOA_API_KEY", "").strip()
    if not key or not all(c.isalnum() or c in "-_." for c in key):
        raise ValueError("Invalid key format")
    cfg = 'header = "Authorization: Bearer ' + key + '"\n'
    cfg += (
        "data = "
        + json.dumps(json.dumps(data, ensure_ascii=False), ensure_ascii=False)
        + "\n"
    )
    return subprocess.run(
        [
            "curl",
            "-q",
            "-fsS",
            "--max-time",
            "165",
            "-H",
            "Content-Type: application/json",
            "-K",
            "-",
            endpoint() + "/chat/completions",
        ],
        input=cfg,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


if __name__ == "__main__":
    sys.stdout.write(complete(json.load(sys.stdin)))
