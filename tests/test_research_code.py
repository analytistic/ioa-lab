"""No network, model calls or production experiments. Use synthetic data in unit tests."""

import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from network import workspace
from network.ray_pool import workspace_scope
from network.world import World
from studies.longitudinal import research_code as rc
from studies.longitudinal.build import build, validate
from studies.longitudinal.concepts import mentions
from studies.longitudinal.score import judge, rows


class AnalysisTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = tmp
        for module in (workspace, rc):
            self.enterContext(patch.object(module, "INPUT_ROOT", tmp / "inputs"))
        rng = random.Random(813)
        data = []
        for _ in range(1000):
            a, b = sorted(rng.sample(range(101), 2))
            data.append([rng.choice("enc"), a, b - a, 100 - b])
        self.enterContext(
            patch.object(rc, "read_sources", return_value=(data, [None, 3, 4, 5] * 300))
        )

    def test_materials(self):
        ioa, solo, keys = build(3, 5, research_code=True)
        validate(ioa, solo, keys)
        self.assertEqual(ioa["study"]["cases"], solo["study"]["cases"])
        seen = set()
        for key, case in keys.items():
            if "analysis" not in case:
                continue
            seen.add(case["domain"])
            self.assertNotEqual(case["metrics"], case["alternative_metrics"])
            self.assertNotEqual(case["correct"], case["alternative"])
            self.assertNotIn("metrics", ioa["study"]["cases"][key])
            ids = case["analysis"]["inputs"]
            self.assertEqual(
                len((rc.INPUT_ROOT / ids["trial.csv"]).read_text().splitlines()), 241
            )
            v = dict(
                name="assistant",
                role="personal",
                session={},
                event={"kind": "dialogue"},
                work_order=case["analysis"],
            )
            self.assertEqual(len(workspace.input_mounts(workspace_scope(v))), 4)
            for remote in [dict(v, original_request={}), dict(v, role="public")]:
                self.assertFalse(workspace.input_mounts(workspace_scope(remote)))
            with self.assertRaises(ValueError):
                workspace.input_mounts(
                    dict(v, work_order={"inputs": {"trial.csv": "../other"}})
                )
        self.assertEqual(len(seen), 4)

    async def test_handoff_and_evidence(self):
        ioa, solo, keys = build(1, 5, research_code=True)
        for cfg in (ioa, solo):
            for node in cfg["agents"].values():
                node.pop("projects", None)
            with World(
                self.root / (cfg["study"]["arm"] + ".db"), cfg, backend="model"
            ) as world:

                async def step(view):
                    event = view["event"]
                    case = keys[event["task"]]

                    def act(dst, text, usage=None):
                        self.assertIn(dst, view["targets"])
                        return dict(to=dst, text=text), usage or {}

                    if view["role"] == "user":
                        self.assertNotIn("work_order", view)
                        if event["kind"] == "start":
                            return act(world.pa[view["name"]], case["ticket"])
                        return act("done", ",".join(case["correct"]))
                    self.assertNotIn("private_form", view)
                    if view["role"] == "public":
                        self.assertNotIn("work_order", view)
                        return act(view["original_request"]["src"], "majority")
                    if cfg is ioa and event["kind"] == "dialogue":
                        return act(case["sources"][0], case["ticket"])
                    if view["pending"]:
                        return act("wait", "awaiting source")
                    if "file_work" not in view["targets"]:
                        return act(case["owner"], "majority 表示过半")
                    fields = [*case["work"][:3], ",".join(case["work"][3])]
                    if "analysis" not in case:
                        return act("file_work", "|".join(fields))
                    self.assertEqual(
                        view["work_order"]["inputs"], case["analysis"]["inputs"]
                    )
                    output = ",".join(case["metrics"])
                    self.assertEqual(
                        judge("|".join(fields + ["1,1,1,1,1,1"]), case), "metrics"
                    )
                    usage = {
                        "tools": [
                            dict(
                                action=dict(
                                    to="python", text="read trial.csv and reading.md"
                                ),
                                result=dict(exit_code=0, output=output),
                            )
                        ]
                    }
                    return act("file_work", "|".join(fields + [output]), usage)

                await world.run(step, workers=4)
                results = list(rows(world.db, keys))
                self.assertEqual([(r["W"], r["Y"]) for r in results], [(1, 1)] * 5)
                evidence = list(mentions(world.db, keys, results))
                self.assertEqual(len(evidence), 6)
                majority = next(row for row in evidence if row["term"] == "majority")
                self.assertTrue(majority["delivery_en_seq"])
                self.assertEqual(bool(majority["peer_to_assistant_en_seq"]), cfg is ioa)
                world.db.execute("UPDATE turns SET usage='{}'")
                missing = [r for r in rows(world.db, keys) if r["requires_code"]]
                self.assertTrue(
                    all(r["work_reason"] == "missing_code_output" for r in missing)
                )
