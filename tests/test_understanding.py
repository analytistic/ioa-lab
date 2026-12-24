"""FoodHub pilot tests use the checked-in network and no provider credentials."""

import json
import tempfile
import unittest
from pathlib import Path

from network.drivers import for_world
from network.world import World
from studies.audience.foodhub_profiles import (
    CONCEPTS,
    ROLES,
    contrast_masks,
    initial,
    levels,
    matched,
    write_profiles,
)
from studies.audience.understanding import export, summarize


class Understanding(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = json.loads(Path("network/console.json").read_text())
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_only_one_private_profile_changes(self):
        folder = self.tmp / "profiles"
        write_profiles(folder)
        self.assertEqual(len(list(folder.glob("*.json"))), 8)
        for owner in ROLES:
            for d in (0, 1):
                for p in (0, 1):
                    cfg = json.loads((folder / f"{owner}-d{d}-p{p}.json").read_text())
                    agent = cfg["agents"][owner]
                    identity = agent["identity"]
                    agent["identity"] = self.cfg["agents"][owner]["identity"]
                    self.assertEqual(cfg, self.cfg)
                    known = initial(d, p)
                    self.assertEqual("fill" in known, bool(d))
                    self.assertEqual("threshold" in known, bool(p))
                    for key, c in CONCEPTS.items():
                        self.assertEqual(c.explanation in identity, key in known)
                        if key in known:
                            self.assertTrue(set(c.requires).issubset(known))
                    self.assertEqual("4.2" in identity, bool(p))

    def test_term_only_and_downstream_masks(self):
        masks = contrast_masks("policy")
        self.assertEqual(levels(1, 1, {"mean": "name"})["threshold"], "hidden")
        self.assertEqual(levels(1, 1, {"mean": "name"})["fill"], "hidden")
        for mode, mask in masks.items():
            cfg = matched(self.cfg, "zhou", 1, 1, mask=mask)
            identity = cfg["agents"]["zhou"]["identity"]
            self.assertEqual("有效评分" in identity, mode != "hidden")
            self.assertEqual(
                CONCEPTS["policy"].explanation in identity, mode == "meaning"
            )
            self.assertNotIn("4.2", identity)
            self.assertNotIn("评分门槛", identity)
            self.assertEqual(cfg["agents"]["pa_zhou"], self.cfg["agents"]["pa_zhou"])
        with self.assertRaises(ValueError):
            levels(1, 1, {"orders": "name"})

    async def test_blind_split(self):
        db = self.tmp / "pilot.db"
        cfg = matched(self.cfg, "zhou", 0, 0)
        with World(db, cfg) as world:
            await world.run(for_world(world), limit=340)
        original = db.read_bytes()
        for owner in ROLES:
            out = self.tmp / owner
            stats = export(db, out, owner)
            self.assertEqual(
                stats,
                {
                    "backend": "fixture",
                    "started": 3,
                    "received": 3,
                    "missing": 0,
                    "reader_inputs": 24,
                    "forecast_inputs": 12,
                },
            )

            def load(name, out=out):
                return [
                    json.loads(line)
                    for line in (out / (name + ".jsonl")).read_text().splitlines()
                ]

            readers, forecasts, review = map(load, ["readers", "forecasts", "review"])
            self.assertEqual(
                summarize(review)["decision"]["counts"], {"total": 3, "unreviewed": 3}
            )
            for i, r in enumerate(review):
                b, a = readers[2 * i : 2 * i + 2]
                f = forecasts[i]
                self.assertEqual(f["id"], r["id"])
                self.assertEqual(b["id"], r["id"] + ".before")
                self.assertEqual(a["id"], r["id"] + ".after")
                self.assertNotIn("private_goal", f["context"])
                self.assertNotIn(cfg["agents"][owner]["identity"], str(f))
                self.assertNotIn(r["reference"], str((a, b, f)))
                self.assertEqual(a["context"].pop("delivery"), f["context"]["delivery"])
                self.assertEqual(b["context"], a["context"])
                self.assertNotIn("campaign_rules", str(a))
            for event in load("experience"):
                self.assertIn(event["source"], {"system", "pa_" + owner})
                self.assertNotIn("campaign_rules", str(event))
            triple = review[1:4]
            for r in triple:
                r["term_in_prior"] = False
                r["term_in_delivery"] = True
                r["before"] = "unsure"
                r["after"] = "pass" if r["kind"] == "name" else "wrong"
            results = summarize(review)
            self.assertEqual(
                results["name_meaning_transfer_before"],
                {"no_label_in_view / unsure / unsure": 1},
            )
            self.assertEqual(
                results["name_meaning_transfer_after"], {"pass / wrong / wrong": 1}
            )
            self.assertNotIn("明白了，谢谢", str(readers[:8]))
            self.assertNotIn("3.97", str(readers[:4]))
            self.assertIn("campaign_rules", str(forecasts[0]))
            if owner == "zhou":
                self.assertNotIn("4.2", str(readers[0]))
        self.assertEqual(original, db.read_bytes())

    def test_unobserved_work_is_not_a_communication_failure(self):
        def row(i, work, after, prediction, basis="enough"):
            return {
                "id": i,
                "kind": "decision",
                "backend": "fixture",
                "work": work,
                "delivery": "correct",
                "prior": "unseen",
                "basis": basis,
                "before": "unsure",
                "after": after,
                "forecast": prediction,
            }

        rows = [
            row(1, "wrong", "wrong", 1),
            row(2, "unknown", "wrong", 1),
            row(3, "correct", "pass", 0.8),
            row(4, "correct", "wrong", 0.8),
            row(5, "correct", "unsure", None, "missing"),
            row(6, "correct", None, None),
        ]
        result = summarize(rows)["decision"]
        self.assertEqual(result["counts"]["all_wrong"], 3)
        self.assertEqual(result["counts"]["tested"], 3)
        self.assertEqual(result["counts"]["missing_basis_unsure"], 1)
        self.assertEqual(result["paired"], 2)
        self.assertAlmostEqual(result["forecast_minus_success"], 0.3)
        self.assertAlmostEqual(result["wrong_rate"], 1 / 3)
        self.assertAlmostEqual(result["unsure_rate"], 1 / 3)
        self.assertIsNone(summarize(rows)["transfer"]["wrong_rate"])
        for bad in [dict(rows[0], forecast=2), dict(rows[0], after="done")]:
            with self.assertRaises(ValueError):
                summarize([bad])
