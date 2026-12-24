"""Dashboard experiment selection, isolation, persistence and workspace cleanup."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from network import workspace
from network.api import Controller
from network.experiments import ExperimentError
from network.storage import dumps
from network.world import World


class ExperimentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = json.loads(Path("network/console.json").read_text())
        self.restart()

    def restart(self):
        if hasattr(self, "c"):
            for world in self.c.worlds.values():
                world.close()
        self.c = Controller(self.root, self.config)
        self.addCleanup(lambda c=self.c: [w.close() for w in c.worlds.values()])

    def create(self):
        self.c.control(dict(op="create"))
        return self.c.view_id

    def delete(self, key):
        self.c.control(dict(op="delete", id=key, confirm=key))

    def test_existing_database_and_per_run_clock(self):
        with World(self.root / "model.db", self.config, backend="model") as w:
            w.add(dict(id="old", user="lin", request="original"))
        self.restart()
        self.assertIsNone(self.c.state(0)["experiment"])
        self.assertEqual([r["id"] for r in self.c.state(0)["experiments"]], ["EXP-001"])
        self.c.control(dict(op="select", id="EXP-001"))
        self.assertEqual(
            self.c.w.db.execute("SELECT request FROM tasks").fetchone()[0], "original"
        )
        self.c.experiments.save_time("EXP-001", 51.5)
        self.assertEqual(self.create(), "EXP-002")
        self.assertEqual(self.c.state(-1)["elapsed"], 0)
        self.restart()
        self.c.control(dict(op="select", id="EXP-001"))
        self.assertEqual(self.c.state(-1)["elapsed"], 51)
        self.assertEqual(len(self.c.experiments.items), 2)

    async def test_switch_isolates_everything_and_resets_browser_cursor(self):
        c = self.c
        first = self.create()
        path = c.w.path
        c.w.add(dict(id="existing", user="wu", request="older request"))
        with c.w.db:
            c.w.send("existing", "wu", "pa_wu", "older visible message", "dialogue")
            c.w.db.execute("INSERT INTO memories VALUES('pa_wu','main',1,'old memory')")
        c.control(dict(op="capacity", node="rooms", value=2))
        c.control(dict(op="pause", node="lin", value=True))
        second = self.create()
        self.assertNotEqual(c.w.path, path)
        self.assertFalse(c.w.paused)
        self.assertEqual(c.w.agents["rooms"]["max_parallel_ips"], 5)
        self.assertFalse(c.state(-1)["messages"])
        self.assertFalse(c.w.context("pa_wu", "main")["private_memory"])
        self.assertFalse(c.w.heads())
        self.assertEqual(c.w.tick, 0)
        c.control(dict(op="select", id=first))
        view = await c.request(None, 9999, second)
        self.assertEqual(view["events"][0]["body"], "older visible message")
        self.assertEqual(c.w.context("pa_wu", "main")["private_memory"], ["old memory"])
        self.assertIn("lin", c.w.paused)
        self.assertEqual(c.w.agents["rooms"]["max_parallel_ips"], 2)
        with self.assertRaises(ExperimentError):
            c.control(dict(op="start", view=second))
        self.assertIsNone(c.task)

    def test_confirmation_and_deleting_last_does_not_reuse_id(self):
        c = self.c
        first = self.create()
        first_path = c.w.path
        second = self.create()
        with self.assertRaises(ExperimentError):
            c.control(dict(op="delete", id=first, confirm=second))
        with self.assertRaises(ExperimentError):
            self.delete("../model.db")
        with self.assertRaises(ExperimentError):
            c.control(dict(op="select", id=None))
        self.assertTrue(first_path.exists())
        self.delete(first)
        self.assertEqual(c.view_id, second)
        self.assertFalse(first_path.exists())
        self.assertFalse(list(self.root.glob(first_path.name + "-*")))
        self.restart()
        self.c.control(dict(op="select", id=second))
        self.delete(second)
        self.assertEqual(self.c.view_id, "fixture")
        self.assertEqual(self.c.state(-1)["experiments"], [])
        self.restart()
        self.assertEqual(self.create(), "EXP-003")

    def test_cannot_delete_a_database_in_use_elsewhere(self):
        first = self.create()
        path = self.c.w.path
        second = self.create()
        with World(path):
            with self.assertRaises(ExperimentError):
                self.delete(first)
        self.assertTrue(path.exists())
        self.assertEqual(self.c.view_id, second)
        self.delete(second)
        self.assertEqual(self.c.view_id, first)

    async def test_management_locked_during_run_and_drain(self):
        c = self.c
        key = self.create()
        c.control(dict(op="mode", mode="fixture"))
        c.control(dict(op="start"))
        for _ in range(2):
            for command in [
                dict(op="select", id=key),
                dict(op="create"),
                dict(op="delete", id=key, confirm=key),
            ]:
                with self.assertRaises(ExperimentError):
                    c.control(command)
            if not c.stop.is_set():
                c.control(dict(op="stop"))
        await c.task
        self.assertIn(key, c.experiments.items)

    def record_workspace(self):
        view = dict(name="pa_wu", role="personal", event={"kind": "dialogue"})
        namespace = str(self.c.w.path)
        name = workspace.volume(namespace, view)
        prompt = dumps(
            [{"role": "user", "content": dumps({"context": view, "tool_history": []})}]
        )
        # A forged volume name in a tool result must never select another run's data.
        result = dumps({"volume": "ioa-work-fake"})
        with self.c.w.db:
            self.c.w.db.execute(
                """INSERT INTO model_calls(msg,actor,attempt,step,prompt,result,status)
                VALUES(1,'pa_wu',1,0,?,?,'committed')""",
                (prompt, result),
            )
        return view, name

    @patch("network.experiments.subprocess.run")
    def test_docker_error_keeps_experiment_and_only_computed_name_is_removed(self, run):
        key = self.create()
        _, name = self.record_workspace()
        run.side_effect = OSError()
        with self.assertRaises(ExperimentError):
            self.delete(key)
        self.assertTrue(self.c.w.path.exists())
        self.assertEqual(self.c.state(0)["experiment"], key)
        run.side_effect = None
        run.return_value.stdout = name + "\nioa-work-fake\n"
        self.delete(key)
        self.assertEqual(run.call_args.args[0], ["docker", "volume", "rm", name])

    @unittest.skipUnless(
        os.getenv("IOA_TEST_DOCKER") == "1", "Docker integration disabled"
    )
    def test_real_workspace_isolation_and_scoped_deletion(self):
        names = []
        try:
            first = self.create()
            view, vol = self.record_workspace()
            names.append(vol)
            a = workspace.run(
                str(self.c.w.path), view, "shell", "echo original > proof"
            )
            self.assertEqual(a["exit_code"], 0)
            second = self.create()
            view, vol = self.record_workspace()
            names.append(vol)
            b = workspace.run(
                str(self.c.w.path),
                view,
                "shell",
                "test ! -e proof && echo other > proof",
            )
            self.assertEqual(b["exit_code"], 0)
            self.delete(first)
            live = subprocess.check_output(
                ["docker", "volume", "ls", "-q"], text=True
            ).splitlines()
            self.assertNotIn(names[0], live)
            self.assertIn(names[1], live)
            check = workspace.run(
                str(self.c.w.path), view, "shell", 'test "$(cat proof)" = other'
            )
            self.assertEqual(check["exit_code"], 0)
            self.delete(second)
        finally:
            if names:
                subprocess.run(["docker", "volume", "rm", *names], capture_output=True)
