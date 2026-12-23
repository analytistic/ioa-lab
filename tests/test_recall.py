import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from network import recall
from network.drivers import model_driver
from network.world import World


class Recall(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.db"
        self.config = json.loads(Path("network/world.json").read_text())
        for a in self.config["agents"].values():
            if a["kind"] == "user":
                a.update(agenda=[], user_checkins=False)

    def seed(self, w, actor, scope):
        data = [
            (actor, scope, -50, "Lighting schedule at noon"),
            (actor, "*", -49, "Lighting stage map"),
            (actor, "*", -48, "lighting STAGE map"),
            (actor, scope, -47, "布展物资在东门"),
            (actor, "foreign", -46, "Lighting hidden"),
            ("other", scope, -45, "Lighting secret"),
        ]
        for key in [scope, "*"]:
            data.extend((actor, key, i - 30, f"unrelated {i}") for i in range(11))
            data.append((actor, key, -1, "Lighting latest"))
        with w.db:
            w.db.executemany("INSERT INTO memories VALUES(?,?,?,?)", data)

    async def test_initial_and_resume(self):
        self.config["agents"]["pa_mei"]["shared_memory"] = True

        async def driver(v):
            if v["role"] == "user":
                return dict(
                    to="pa_mei" if v["event"]["kind"] == "start" else "done",
                    text="Lighting",
                ), {}
            seen.append(v)
            return dict(
                to="note" if len(seen) == 1 else "mei", text="Lighting revision"
            ), {}

        seen = []
        with World(self.path, self.config) as w:
            self.seed(w, "pa_mei", "main")
            w.add(dict(id="demo", user="mei", request="Lighting"))
            await w.run(driver, limit=2)
            v = seen[0]
            self.assertEqual(len(v["private_memory"]), 12)
            self.assertEqual(len(v["shared_memory"]), 12)
            self.assertEqual({r["seq"] for r in v["recalled_memory"]}, {-50, -48})
            with w.db:
                w.db.execute(
                    "INSERT INTO memories VALUES('pa_mei','*',-40,'Lighting replacement')"
                )
        with World(self.path, None) as w:
            await w.run(driver, limit=5)
            self.assertEqual(seen[1]["recalled_memory"], seen[0]["recalled_memory"])
            self.assertIn("Lighting revision", seen[1]["private_memory"])
            self.assertIn(
                "Lighting replacement", str(recall.lookup(w, seen[1], "lighting"))
            )

    @patch.dict(os.environ, IOA_MODEL="test", IOA_DOCKER="0")
    async def test_scoped_model_tool(self):
        with World(self.path, self.config) as w:
            w.add(dict(id="demo", user="mei", request="启动"))
            w.send("demo", "pa_mei", "venue", "Lighting", "request")
            m = next(m for m in w.heads() if m["dst"] == "venue")
            self.seed(w, "venue", m["thread"])
            v = w.view(m)
            self.assertEqual([r["seq"] for r in v["recalled_memory"]], [-50])
            self.assertEqual(
                [r["seq"] for r in recall.lookup(w, v, "查一下布展物资")["results"]],
                [-47],
            )
            self.assertEqual(recall.lookup(w, v, "anythingelse")["results"], [])
            with (
                patch("shutil.which", return_value="node"),
                patch("pathlib.Path.exists", return_value=True),
                patch(
                    "harness.generate",
                    side_effect=[
                        (dict(to="memory_search", text="Lighting"), {}),
                        (dict(to="pa_mei", text="ok"), {}),
                    ],
                ) as gen,
            ):
                _, usage = await model_driver(w.config, database=w.path, world=w)(v)
                self.assertIn(
                    "memory_search", gen.call_args_list[0].args[-1][0]["content"]
                )
                results = usage["tools"][0]["result"]["results"]
                self.assertEqual({x["seq"] for x in results}, {-1, -50})
                self.assertIn("tool_history", gen.call_args.args[-1][1]["content"])

    def test_limits_and_ranking(self):
        with World(self.path, self.config) as w:
            with w.db:
                w.db.executemany(
                    "INSERT INTO memories VALUES('venue','scope',?,?)",
                    [(i, f"stage {i}") for i in range(20)] + [(-1, "stage cart")],
                )
            event = dict(
                id=1, dst="venue", body="stage cart", thread="scope", channel="ip"
            )
            v = w.context("venue", w.ips["pa_mei"], "scope")
            hits = recall.automatic(w.db, event, dict(id=1), v)
            self.assertEqual([h["seq"] for h in hits], [-1, 7, 6])
            self.assertEqual(
                len(recall.search(w.db, "venue", "scope", False, "stage")), 5
            )
