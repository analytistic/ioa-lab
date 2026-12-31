"""Registry of dashboard experiments. A model run owns one SQLite file and its workspaces."""

import json
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from pathlib import Path

from . import workspace
from .storage import WorldBusy
from .world import World


class ExperimentError(ValueError):
    """A user-facing error that contains no internal paths or model output."""


def identifier(number):
    return f"EXP-{number:03d}"


class Experiments:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.registry = self.directory / "experiments.sqlite"
        self.items = {}
        legacy = self.directory / "model.db"
        # A demo-only session must not create any files.
        if self.registry.exists() or legacy.is_file():
            with self.connect() as db:
                if legacy.is_file() and not legacy.is_symlink():
                    stat = legacy.stat()
                    db.execute(
                        "INSERT OR IGNORE INTO runs(id,created) VALUES(1,?)",
                        (getattr(stat, "st_birthtime", stat.st_mtime),),
                    )
                for number, created, elapsed in db.execute(
                    "SELECT id,created,elapsed FROM runs ORDER BY id"
                ):
                    self.remember(number, created, elapsed)

    @contextmanager
    def connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.registry)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs(
                id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, elapsed REAL NOT NULL DEFAULT 0)""")
            yield db

    def remember(self, number, created, elapsed):
        key = identifier(number)
        self.items[key] = dict(id=key, created=created, elapsed=elapsed)
        return key

    def _path(self, number):
        return self.directory / (
            "model.db" if number == 1 else f"model-{number:03d}.db"
        )

    def path(self, key):
        if not isinstance(key, str) or key not in self.items:
            raise ExperimentError("实验不存在，请刷新列表")
        path = self._path(int(key[4:]))
        if path.is_symlink() or not path.is_file():
            raise ExperimentError("实验文件不可用，请检查实验目录")
        return path

    def create(self, config):
        created = time.time()
        with self.connect() as db:
            number = db.execute(
                "INSERT INTO runs(created) VALUES(?)", (created,)
            ).lastrowid
            path = self._path(number)
            if path.exists() or path.is_symlink():
                raise ExperimentError("实验文件已存在，未覆盖任何记录")
            w = World(path, config, backend="model")
        return self.remember(number, created, 0), w

    def save_time(self, key, elapsed):
        with self.connect() as db:
            db.execute("UPDATE runs SET elapsed=? WHERE id=?", (elapsed, int(key[4:])))
        self.items[key]["elapsed"] = elapsed

    def open(self, key):
        try:
            w = World(self.path(key))
        except WorldBusy as exc:
            raise ExperimentError("实验正被另一个进程使用") from exc
        if w.backend != "model":
            w.close()
            raise ExperimentError("该文件不属于模型实验")
        return w

    def delete(self, key, loaded):
        path = self.path(key)
        if loaded is not None and loaded.path != path.resolve():
            raise ExperimentError("实验已切换，请重新确认")
        w = loaded or self.open(key)
        try:
            # Keep the exclusive runner lock while removing the data. Docker
            # failures leave the database and registry available for a retry.
            # Let SQLite close its journal and shared-memory files before
            # unlinking the database. A live reader can prevent this transition.
            try:
                if w.db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                    raise ExperimentError("实验仍在使用，未删除")
            except sqlite3.OperationalError as exc:
                raise ExperimentError("实验仍在使用，未删除") from exc
            remove_workspaces(w)
            with self.connect() as db:
                db.execute("DELETE FROM runs WHERE id=?", (int(key[4:]),))
                path.unlink()
            del self.items[key]
        finally:
            if loaded is None or key not in self.items:
                w.close()
        Path(str(path) + ".runner.lock").unlink(missing_ok=True)


def remove_workspaces(world):
    """Recompute names from the local database namespace, never trust tool output."""
    names = set()
    # The request is saved before each model call. Include interrupted calls
    # in case Docker created a volume before the result could be saved.
    for (prompt,) in world.db.execute("""
        SELECT prompt FROM model_calls WHERE status='interrupted'
           OR result LIKE '%"volume":"ioa-work-%'
           OR (status='error' AND (output LIKE '%"shell"%' OR output LIKE '%"python"%'))
    """):
        payload = json.loads(json.loads(prompt)[-1]["content"])
        view = payload.get("context", payload)
        if view["role"] in ("personal", "public"):
            names.add(workspace.volume(str(world.path), view))
    for (principal,) in world.db.execute("SELECT principal FROM file_workspaces"):
        names.add(workspace.volume(str(world.path), json.loads(principal)))
    if not names:
        return
    try:
        existing = subprocess.run(
            ["docker", "volume", "ls", "-q", "--filter", "name=ioa-work-"],
            check=True,
            text=True,
            capture_output=True,
            timeout=5,
        ).stdout.splitlines()
        owned = sorted(names.intersection(existing))
        if owned:
            subprocess.run(
                ["docker", "volume", "rm", *owned],
                check=True,
                capture_output=True,
                timeout=20,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ExperimentError(
            "工作空间未清理完成，实验记录已保留。请检查 Docker 后再试"
        ) from exc
