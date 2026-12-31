import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from network import tools
from network.drivers import for_world, prompt
from network.rate import ModelRate
from network.world import World
from studies.longitudinal.build import build, validate


class StudyTests(unittest.IsolatedAsyncioTestCase):
    def test_editor_material_is_public_and_stable_per_activity(self):
        from studies.longitudinal import editorial

        cfg, _, _ = build(1, 1)
        with World(None, cfg) as world:
            world.release(False)
            views = [world.view(m) for m in world.heads() if m["kind"] == "initiative"]
            self.assertEqual(len(views), 20)
            for view in views:
                node = world.agents[view["name"]]
                self.assertTrue(node["creator_focus"])
                example = view["initiative"]["public_example"]
                self.assertIn("Synthetic", example["source"])
                topic = node["creator_topic"]
                task = view["event"]["task"]
                self.assertEqual(example["case"], editorial.example(topic, task))
                self.assertNotEqual(
                    example["case"], editorial.example(topic, task + "-new")
                )
                self.assertNotIn("private_form", view)

    async def test_waiting_for_rpm_does_not_block_other_channels(self):
        _, solo, _ = build(64, 1)
        with (
            tempfile.TemporaryDirectory() as tmp,
            World(Path(tmp) / "world.db", solo, backend="model") as w,
        ):
            w.rate = ModelRate(w.db)
            w.rate.defer(time.time() + 300)
            stop = asyncio.Event()
            task = asyncio.create_task(w.run(for_world(w), experiment=True, stop=stop))
            try:
                async with asyncio.timeout(6):
                    while w.rate.waiting.total() < 64:
                        if task.done():
                            self.fail(f"early exit: {task.exception()}")
                        await asyncio.sleep(0.01)
                self.assertEqual(len(w.active), 64)
                self.assertFalse(w.model_slots.locked())
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM model_calls").fetchone()[0], 0
                )
            finally:
                stop.set()
                w.rate.stop()
                await asyncio.wait_for(task, 5)
            self.assertFalse(w.rate.waiting)
            self.assertEqual(len(w.heads()), 64)

    async def test_paired(self):
        cfg, solo, ans = build(2, 5)
        validate(cfg, solo, ans)
        for config in [cfg, solo]:
            for agent in config["agents"].values():
                agent.pop("projects", None)
            with tempfile.TemporaryDirectory() as tmp:
                db = Path(tmp) / "world.db"
                with World(db, config, backend="model") as w:

                    async def step(v):
                        e = v["event"]
                        x = ans[e["task"]]
                        name = v["name"]

                        def send(dst, text):
                            self.assertIn(dst, v["targets"])
                            return dict(to=dst, text=text), {}

                        if v["role"] == "user":
                            if e["kind"] == "start":
                                self.assertNotIn("private_form", v)
                                return send(w.pa[name], x["ticket"])
                            self.assertEqual(v["private_form"]["rows"], x["private"])
                            return send("done", ",".join(x["correct"]))
                        assert "private_form" not in prompt(v)[1]["content"]
                        if v["role"] == "public":
                            return send(v["original_request"]["src"], "verified")
                        if config is solo:
                            self.assertFalse(v["contacts"])
                            self.assertFalse(set(w.ips) & set(v["targets"]))
                            self.assertNotIn(
                                "add_contact",
                                tools.available(w.agents[name], v, w, None),
                            )
                        elif e["kind"] == "dialogue":
                            return send(x["sources"][0], x["ticket"])
                        elif v["pending"]:
                            return send("wait", "await reply")
                        if "file_work" in v["targets"]:
                            self.assertNotIn(x["owner"], v["targets"])
                            return send(
                                "file_work",
                                " | ".join(x["work"][:3] + [",".join(x["work"][3])]),
                            )
                        return send(x["owner"], "解释和决定")

                    await w.run(step, workers=8)
                    self.assertTrue(w.completed())
                    self.assertEqual(
                        w.db.execute("select count(*) from study_work").fetchone()[0],
                        10,
                    )
                    self.assertEqual(
                        w.db.execute(
                            "select count(*) from study_choices where kind='submit'"
                        ).fetchone()[0],
                        10,
                    )
                    self.assertEqual(
                        w.db.execute(
                            "select count(*) from study_checkpoints"
                        ).fetchone()[0],
                        4,
                    )
                with World(db) as w:
                    self.assertTrue(w.completed())

    async def test_combined_limit(self):
        cfg, solo, _ = build(2, 1)
        with World(None, cfg) as a, World(None, solo) as b:
            group = [ModelRate(x.db) for x in (a, b)]
            ModelRate.share(*group, limit=150)
            now = time.time()
            for w in (a, b):
                w.db.executemany(
                    "INSERT INTO model_calls(started,msg,actor,attempt,step,status) VALUES(?,?,0,1,1,0)",
                    [(now - 55 + i / 2, i) for i in range(75)],
                )
            self.assertEqual(group[0].state()["actual"], 150)
            self.assertEqual(group[1].limit, 150)
            self.assertGreaterEqual(group[1].delay(now), 5)
            self.assertEqual(group[0].state()["local_actual"], 75)
            group[1].defer(now + 15)
            self.assertEqual(group[0].delay(now), 15)
            group[0].stop()
            self.assertFalse(group[1].stopped)
            group[1].set_limit(120)
            self.assertEqual(group[0].limit, 120)
