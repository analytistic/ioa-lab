"""Run inside a disposable offline container with only one workspace mounted."""

import base64
import json
import os
import stat
import sys
import uuid
from contextlib import contextmanager


@contextmanager
def parent_of(relative, create=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/workspace", flags)
    try:
        parts = relative.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise ValueError("Invalid path")
        for piece in parts[:-1]:
            if create:
                try:
                    os.mkdir(piece, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(piece, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, parts[-1]
    finally:
        os.close(fd)


def read(path, remaining):
    with parent_of(path) as (fd, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
            meta = os.fstat(stream.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_size > remaining:
                raise ValueError("Expected a regular workspace file within the limit")
            data = stream.read(remaining + 1)
            if len(data) > remaining:
                raise ValueError("Too large")
            return data


def write(path, encoded):
    with parent_of(path, True) as (fd, name):
        tmp = ".incoming-" + uuid.uuid4().hex
        handle = os.open(tmp, os.O_EXCL | os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(base64.b64decode(encoded, validate=True))
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    args = json.load(sys.stdin)
    if "write" in args:
        for path, encoded in args["write"].items():
            write(path, encoded)
        print("{}")
    else:
        result = []
        left = args["limit"]
        for path in args["read"]:
            data = read(path, left)
            left -= len(data)
            result.append(base64.b64encode(data).decode("ascii"))
        print(json.dumps(result))
