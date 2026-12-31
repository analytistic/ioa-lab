"""One private dotenv file for the local server and CLI. Never source it in a shell."""

import fcntl
import io
import json
import os
import re
import stat
from contextlib import contextmanager

from dotenv.parser import parse_stream

from transport import valid_key, validate_endpoint

from .experiments import ExperimentError
from . import key_pool

# Numeric slots keep arbitrary provider/model IDs distinct, including case and punctuation.
_FIELDS = {
    "MODEL": "model",
    "BASE_URL": "url",
    "API_KEY": "key",
    "ENABLED": "enabled",
    "MAX_TOKENS": "max_tokens",
    "REASONING_EFFORT": "reasoning_effort",
    "THINKING_BUDGET": "thinking_budget",
    "REVISION": "revision",
    "KEY_POOL": "pool",
}
_DEFAULTS = ("IOA_MODEL", "IOA_BASE_URL", "IOA_API_KEY")
_PREFIX = "IOA_PROFILE_"
_INVALID = "模型配置无效，请检查 .env 文件。"


def _decode(text):
    defaults, groups, rest = {}, {}, []
    for entry in parse_stream(io.StringIO(text)):
        name = entry.key or ""
        if entry.error:
            raise ExperimentError(_INVALID)
        if not name.startswith(_PREFIX):
            rest.append(entry.original.string)
            if name in _DEFAULTS:
                defaults[name] = (entry.value or "").strip()
            continue
        match = re.fullmatch(r"IOA_PROFILE_([1-9][0-9]*)_([A-Z_]+)", name)
        if not match or match[2] not in _FIELDS or entry.value is None:
            raise ExperimentError(_INVALID)
        item = groups.setdefault(match[1], {})
        field = _FIELDS[match[2]]
        if field in item:
            raise ExperimentError(_INVALID)
        value = entry.value
        if field in ("revision", "max_tokens", "thinking_budget"):
            if not re.fullmatch(r"[1-9][0-9]{0,9}", value):
                raise ExperimentError(_INVALID)
            value = int(value)
        if field == "pool":
            try:
                value = json.loads(value)
                key_pool.validate(value)
            except (ValueError, TypeError, RecursionError):
                raise ExperimentError(_INVALID) from None
        if field == "enabled":
            if value.lower() not in ("1", "0", "true", "false"):
                raise ExperimentError(_INVALID)
            value = value.lower() in ("1", "true")
        item[field] = value
    saved = {}
    for item in groups.values():
        model = item.get("model", "")
        if not model or model in saved or not item.get("url"):
            raise ExperimentError(_INVALID)
        item.setdefault("revision", 1)
        saved[model] = item
    return defaults, saved, "".join(rest)


def _encode(rest, saved):
    lines = [rest]
    if rest and not rest.endswith("\n"):
        lines.append("\n")
    for index, item in enumerate(saved.values(), 1):
        for suffix, field in _FIELDS.items():
            value = item.get(field)
            if value is None:
                continue
            if field == "pool":
                value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            if isinstance(value, bool):
                value = int(value)
            value = str(value).replace("\\", "\\\\").replace("'", "\\'")
            lines.append(f"{_PREFIX}{index}_{suffix}='{value}'\n")
    return "".join(lines)


@contextmanager
def _locked(path, create=False):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags |= os.O_CREAT
    try:
        with os.fdopen(os.open(path, flags, 0o600), "r+b") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ExperimentError("模型配置必须是独立的普通文件。")
            os.fchmod(file.fileno(), 0o600)
            yield file
    except (OSError, UnicodeError) as exc:
        raise ExperimentError("无法读写模型配置，请检查文件权限。") from exc


def _write(file, raw, rest, saved):
    # No temporary or backup files containing secrets. Recover from a write
    # failure using only the old bytes in memory while holding the file lock.
    data = _encode(rest, saved).encode()

    def replace(content):
        file.seek(0)
        file.write(content)
        file.truncate()
        file.flush()
        os.fsync(file.fileno())
        file.seek(0)
        if file.read() != content:
            raise OSError("Incomplete configuration write")

    try:
        replace(data)
    except OSError:
        replace(raw)
        raise


def load(path, legacy):
    if legacy.is_symlink() or path.is_symlink():
        raise ExperimentError("模型配置不能使用符号链接。")
    if not legacy.is_file() and not path.is_file():
        return {}, {}
    with _locked(path, create=True) as file:
        raw = file.read()
        defaults, saved, rest = _decode(raw.decode())
        if legacy.is_file():
            # Remove the old copy only after verifying a complete migration.
            with _locked(legacy) as previous:
                try:
                    old = json.loads(previous.read())
                    merged = dict(saved)
                    for name, item in old.items():
                        item = {k: v for k, v in item.items() if v is not None}
                        item.setdefault("model", name)
                        item.setdefault("revision", 1)
                        if name in saved and saved[name] != item:
                            raise ExperimentError(
                                "旧模型配置与 .env 冲突，已保留原文件。"
                            )
                        merged[name] = item
                    verify(merged)
                    if _decode(_encode(rest, merged))[1] != merged:
                        raise ValueError()
                except ExperimentError:
                    raise
                except (AttributeError, TypeError, ValueError):
                    raise ExperimentError(
                        "无法无损迁移旧模型配置，已保留原文件。"
                    ) from None
                _write(file, raw, rest, merged)
                saved = merged
                legacy.unlink()
        verify(saved)
        return defaults, saved


def verify(saved):
    for name, item in saved.items():
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,127}", name)
            or item.get("model") != name
        ):
            raise ExperimentError(_INVALID)
        try:
            validate_endpoint(item["url"])
        except (KeyError, ValueError, TypeError):
            raise ExperimentError(_INVALID) from None
        if item.get("key") and not valid_key(item["key"]):
            raise ExperimentError(_INVALID)


def save(path, defaults, previous, saved):
    with _locked(path, create=True) as file:
        raw = file.read()
        current, profiles, rest = _decode(raw.decode())
        if current != defaults or previous != profiles:
            raise ExperimentError(".env 中的模型配置已变更，请重新加载后端。")
        _write(file, raw, rest, saved)
