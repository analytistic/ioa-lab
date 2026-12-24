"""Deterministic plumbing checks. No LLM calls or research outcomes."""

import json
import tempfile
import unittest
from pathlib import Path

from network.drivers import prompt
from network.research import lookup
from network.world import World
from studies.audience.build import (
    CONCEPTS,
    PROFILES,
    PROJECTS,
    SERVICES,
    scenario,
    starting_knowledge,
)


class Audience(unittest.IsolatedAsyncioTestCase):
    def test_concept_visibility(self):
        self.assertEqual(len(CONCEPTS), len({c["id"] for c in CONCEPTS}))
        for key, project in PROJECTS.items():
            basic = starting_knowledge(key, 0)
            advanced = starting_knowledge(key, 1)
            rows = [c for c in CONCEPTS if c["project"] == key]
            self.assertEqual(
                {int(t) for c in rows for t in c["tasks"]},
                set(range(1, len(project["tasks"]) + 1)),
            )
            for c in rows:
                self.assertIn(c["application"], advanced)
                self.assertEqual(c["application"] in basic, c["basic"] == "掌握")
                if c["basic"] == "有接触":
                    self.assertNotEqual(c["partial"], "-")
                    self.assertIn(c["partial"], basic)
                if c["basic"] == "未接触":
                    self.assertNotIn(c["concept"], basic)

    def test_matched(self):
        worlds = [scenario(i)["agents"] for i in range(4)]
        for key, project in PROJECTS.items():
            actual = [a[key]["identity"] for a in worlds]
            for d, h in PROFILES:
                self.assertEqual(
                    sum(
                        project["domain"][d] in s
                        and project["history"][h] in s
                        and starting_knowledge(key, d) in s
                        for s in actual
                    ),
                    1,
                )
            for agents in worlds:
                self.assertEqual(agents[key]["agenda"], project["tasks"])
                self.assertEqual(agents["pa_" + key], worlds[0]["pa_" + key])
                for service in SERVICES:
                    self.assertEqual(agents[service], worlds[0][service])
                    hits = lookup(agents[service]["knowledge"], key)["results"]
                    self.assertEqual(hits[0]["text"], project["sources"][service])

    async def test_private_views_and_agendas(self):
        for rotation in range(4):
            cfg = scenario(rotation)
            started = {key: [] for key in PROJECTS}
            queried = set()

            async def act(v):
                event = v["event"]
                kind = event["kind"]
                name = v["name"]
                msg = json.dumps(prompt(v), ensure_ascii=False)
                for key, p in PROJECTS.items():
                    if key != name:
                        for secret in p["domain"] + p["history"] + [p["preference"]]:
                            self.assertNotIn(secret, msg)
                    for goal in p["tasks"][
                        len(started[key]) + (key == name and kind == "start") :
                    ]:
                        self.assertNotIn(goal, msg)
                if kind == "start":
                    started[name].append(v["private_goal"])
                    dst, text = "pa_" + name, v["private_goal"]
                elif kind == "clarify":
                    dst, text = "pa_" + name, "我需要向同事交代。"
                elif kind == "check_in":
                    dst, text = "silent", "没有补充"
                elif v["role"] == "user":
                    dst, text = "done", "流程检查结束"
                elif v["role"] == "public":
                    dst, text = v["original_request"]["src"], "Checked."
                elif "wait" in v["targets"]:
                    dst, text = "wait", "Waiting."
                elif kind in ("reply", "continue"):
                    dst, text = name[3:], "已核对"
                elif event["body"] == "我需要向同事交代。":
                    dst, text = "records", "Check " + name[3:]
                    queried.add(event["task"])
                else:
                    dst, text = "clarify", "你打算怎么用结果？"
                return dict(to=dst, text=text), {}

            with (
                tempfile.TemporaryDirectory() as d,
                World(Path(d) / "run.db", cfg, backend="model") as w,
            ):
                await w.run(act, limit=400)
                self.assertEqual(started, {k: p["tasks"] for k, p in PROJECTS.items()})
                self.assertEqual(len(queried), 18)
                self.assertEqual(
                    w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 18
                )
