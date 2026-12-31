"""Exercise real network views and persistence with a local scripted driver."""

import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from network.drivers import prompt
from network.world import World
from studies.longitudinal import owners as o


class Owners(unittest.IsolatedAsyncioTestCase):
    def test_joint_samples(self):
        people = o.cohort(1000)
        self.assertEqual(o.cohort(), people[:300])
        self.assertEqual(len({p["name"] for p in people}), 1000)
        self.assertEqual(
            Counter(p["domain"] for p in people[:300]), {"B": 100, "R": 100, "F": 100}
        )
        self.assertNotEqual(people[:10], o.cohort(10, seed=1))
        for d, src in o.SOURCES.items():
            sample = [p for p in people if p["domain"] == d]
            self.assertTrue(all(p["source"] == src["name"] for p in sample))
            observed = Counter(p["pattern"] for p in sample[: src["n"]])
            self.assertLessEqual(observed, Counter(src["counts"]))
            if len(sample) >= src["n"]:
                self.assertEqual(observed, src["counts"])
        self.assertEqual(len(o.GRAPH), 33)
        with self.assertRaises(ValueError):
            o.evidence(dict(people[0], source="ProgFeed"))
        self.assertGreater(
            len({p["pattern"] for p in people[:300] if p["role"] == people[0]["role"]}),
            1,
        )
        self.assertEqual(
            len({(p["role"], p["past"], p["preference"]) for p in people[:300]}), 300
        )

    def test_unknown_and_conflicting_items(self):
        _, research, finance = o.cohort(3)
        person = dict(research, pattern=".+-")
        self.assertEqual(set(o.evidence(person)), {"R09", "R10"})
        self.assertNotIn("筛选正数", o.render(person))
        self.assertNotIn("过半", o.render(person))
        mixed = o.evidence(dict(finance, pattern="+-++?"))
        self.assertEqual([r["result"] for r in mixed["B01"]], ["答对", "未答对"])
        self.assertEqual(mixed["F03"][0]["result"], "当时选了不知道")
        self.assertNotIn("F12", mixed)
        self.assertEqual(o.relevant(["R11"]), ["B01", "R05", "R06", "R11"])

    def test_three_exposure_levels(self):
        for person in o.cohort(3):
            d = person["domain"]
            key, goal = o.EXAMPLES[d]
            job = {"domain": d, "goal": goal, "concepts": [key, "R10"]}
            a = [
                o.agents(person, [job], lesson=(key, x))
                for x in ("none", "name", "example")
            ]
            u = person["id"]
            self.assertEqual(a[0]["pa_" + u], a[2]["pa_" + u])
            title, story = o.LESSONS[key]
            self.assertNotIn(title, a[0][u]["identity"])
            self.assertIn(title, a[1][u]["identity"])
            self.assertNotIn(story, a[1][u]["identity"])
            self.assertIn(story, a[2][u]["identity"])
            self.assertNotIn(story, str(a[2]["pa_" + u]))
            self.assertEqual(a[0][u]["agenda"], a[2][u]["agenda"])
            with self.assertRaises(ValueError):
                o.agents(person, [dict(job, domain="other")])

    def test_freeze(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "people.json"
            people = o.save(path, size=12, seed=13)
            self.assertEqual(o.load(path), people)
            with self.assertRaises(FileExistsError):
                o.save(path)
            data = json.loads(path.read_text())
            data["users"][0]["pattern"] = "-----"
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                o.load(path)

    def test_network_opening(self):
        people = o.cohort()
        with World(None, o.sample_config(people)) as w:
            w.release(False)
            heads = w.heads()
            self.assertEqual(len(heads), 300)
            self.assertEqual(len(w.agents), 600)
            for m, p in zip(heads, people, strict=True):
                view = w.view(m)
                self.assertEqual(view["targets"], ["pa_" + p["id"]])
                self.assertEqual(view["private_goal"], o.EXAMPLES[p["domain"]][1])
                self.assertNotIn(p["source"], str(prompt(view)))
                self.assertNotIn("owner_study", str(view))

    async def test_knowledge_timeline_and_resume(self):
        p = o.cohort(1)[0]
        u = p["id"]
        pa = "pa_" + u
        note = "【疑问】未评分的记录怎么算，我还没弄懂"
        fix = "【更正】未评分要不要算，得先看这次问什么"
        job = {"domain": "B", "goal": "请先核对报表", "concepts": ["B04"]}
        config = {
            "harness": "pi",
            "agents": o.agents(
                p, [job, dict(job, goal="第二期")], lesson=("B04", "name")
            ),
        }

        async def step(v):
            if v["role"] == "personal":
                content = str(prompt(v))
                for secret in (
                    p["past"],
                    p["preference"],
                    note,
                    fix,
                    "缺失评分与分母",
                    "owner_study",
                    p["source"],
                ):
                    self.assertNotIn(secret, content)
                return {"to": u, "text": "未评分这行要单独看。"}, {}
            if v["event"]["kind"] == "start":
                if v["private_goal"] == "第二期":
                    self.assertEqual(v["private_memory"], [note, fix])
                return {"to": pa, "text": "帮我核对一下。"}, {}
            if not v["private_memory"]:
                return {"to": pa, "text": "请举个例子。", "private_note": note}, {}
            return {"to": "done", "text": "收到", "private_note": fix}, {}

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trial.db"
            with World(path, config) as w:
                await w.run(step, limit=2)
                s = o.knowledge_at(w, p)
                self.assertFalse(s["timeline"])  # queued delivery has not reached user
                self.assertEqual(s["nodes"]["B04"]["material"], "name")
                await w.run(step, limit=1)
                early = o.knowledge_at(w, p, through=3)
                self.assertEqual(
                    [e["kind"] for e in early["nodes"]["B04"]["events"]],
                    ["收到消息", "疑问"],
                )
            with World(path) as w:
                await w.run(step, limit=20)
                self.assertTrue(w.completed())
                self.assertEqual(early, o.knowledge_at(w, p, through=3))
                late = o.knowledge_at(w, p, focus=["B04"])
                self.assertEqual(set(late["nodes"]), {"B01", "B04"})
                self.assertIn(
                    "更正", [e["kind"] for e in late["nodes"]["B04"]["events"]]
                )
                self.assertNotIn("mastered", json.dumps(late))
                self.assertEqual(late["nodes"]["B04"]["initial"], [])
