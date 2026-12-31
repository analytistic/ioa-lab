"""Use system curl's TLS stack. Send credentials through stdin, never argv."""

import json
import math
import os
import shutil
import subprocess
import sys
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
# Dedicated transport exit status, propagated by pi.mjs without the response body.
RATE_LIMIT_EXIT = 29


class RateLimited(RuntimeError):
    """The model provider returned HTTP 429."""

    def __init__(self, message="Model provider returned HTTP 429", *, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def retry_seconds(value):
    """Retry-After is a delay or a UTC HTTP date. Discard invalid headers."""
    try:
        value = value.strip()
        delay = (
            float(value)
            if value.isascii() and value.isdecimal()
            else parsedate_to_datetime(value).timestamp() - time.time()
        )
        if math.isfinite(delay):
            return max(0.0, delay)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def endpoint():
    base = os.getenv("IOA_BASE_URL", "").strip().rstrip("/")
    return validate_endpoint(base)


def validate_endpoint(base):
    u = urlsplit(base)
    if u.port is not None and u.port == 0:
        raise ValueError("Invalid port")
    if (
        not u.hostname
        or u.username is not None
        or u.password is not None
        or any(
            c.isspace() or ord(c) < 32 or c in '\\"{}[]'
            for c in base.replace("[::1]", "::1")
        )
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


def valid_key(key):
    return (
        bool(key) and key.isascii() and all(c.isalnum() or c in "-_.+=/" for c in key)
    )


def complete(data, *, profile=None):
    key = profile.key if profile else os.getenv("IOA_API_KEY", "").strip()
    if not valid_key(key):
        raise ValueError("Invalid key format")
    # Pi and mini both pass their Chat Completions body through this transport.
    if profile:
        data = {**data, **profile.options()}
    if data.get("model") == "hy4":
        data = {"response_format": {"type": "json_object"}, **data}
    cfg = 'header = "Authorization: Bearer ' + key + '"\n'
    cfg += (
        "data = "
        + json.dumps(json.dumps(data, ensure_ascii=False), ensure_ascii=False)
        + "\n"
    )
    pooled = (
        bool(getattr(profile, "slot", ""))
        if profile
        else os.environ.get("IOA_POOL_REQUEST") == "1"
    )
    try:
        return subprocess.run(
            [
                "curl",
                "-q",
                *(["-sS", "--fail-with-body"] if pooled else ["-fsS"]),
                "--write-out",
                "%{stderr}\nIOA_RETRY=%header{retry-after}\nIOA_HTTP=%{http_code}\n",
                "--max-time",
                "165",
                "-H",
                "Content-Type: application/json",
                "-K",
                "-",
                (profile.url if profile else endpoint()) + "/chat/completions",
            ],
            input=cfg,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as error:
        # curl -f uses 22 for every HTTP failure. Only the response status
        # reported by curl counts, never a number in a model or tool message.
        if error.returncode == 22 and (error.stderr or "").endswith("\nIOA_HTTP=429\n"):
            value = error.stderr.rpartition("\nIOA_RETRY=")[2].partition("\n")[0]
            delay = retry_seconds(value)
            if pooled:
                try:
                    data = json.loads(error.stdout or "{}")
                    code = (
                        data.get("error", {}).get("code")
                        if isinstance(data, dict)
                        and isinstance(data.get("error"), dict)
                        else None
                    )
                except (ValueError, RecursionError):
                    code = None
                # Never infer exhaustion from model text. Respect the provider's
                # reset when present, otherwise back off this key for one hour.
                if (
                    code
                    in (
                        "insufficient_quota",
                        "quota_exhausted",
                        "billing_hard_limit_reached",
                    )
                    and not delay
                ):
                    delay = 3600
            raise RateLimited(retry_after=delay) from None
        raise


if __name__ == "__main__":
    try:
        sys.stdout.write(complete(json.load(sys.stdin)))
    except RateLimited as err:
        # Forward only a normalized delay to Pi, never response headers or body.
        sys.stdout.write(json.dumps(err.retry_after))
        raise SystemExit(RATE_LIMIT_EXIT) from None
