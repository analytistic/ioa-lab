"""Integration checks for the default dashboard network. No credentials or model calls."""

import asyncio
import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from network.api import WORKERS, Controller
from network.drivers import for_world
from network.field_demo import ANSWERS, INDEX, LOOKUPS
from network.research import lookup
from network.scenario import PAIRS, STRANDS, dashboard_scenario
from network.world import World


class DashboardNetworkTest(unittest.TestCase):
    def test_user_pairs_answers_and_public_data(self):
        cfg = dashboard_scenario()
        agents = cfg["agents"]
        self.assertEqual(
            Counter(a["kind"] for a in agents.values()),
            {"user": 24, "personal": 24, "public": 16},
        )
        goals = [t for a in agents.values() for t in a.get("agenda", [])]
        self.assertEqual((len(goals), len(set(goals))), (144, 55))
        self.assertEqual(len(INDEX), 42)
        self.assertTrue(set(INDEX).issubset(goals))
        for first, second, a, b in PAIRS:
            self.assertEqual(agents[a[0]]["agenda"], agents[b[0]]["agenda"])
            self.assertNotEqual(agents[a[0]]["identity"], agents[b[0]]["identity"])
            for key, _, bio in (a, b):
                self.assertEqual(agents[key]["agenda"][::2], list(STRANDS[first]))
                self.assertEqual(agents[key]["agenda"][1::2], list(STRANDS[second]))
                self.assertNotIn(bio, agents["pa_" + key]["identity"])
        raw = json.dumps(cfg, ensure_ascii=False)
        for replies in ANSWERS.values():
            for reply in replies:
                self.assertNotIn(reply, raw)
        for forbidden in (
            "ip_address",
            "customer_id",
            "card_number",
            "email_address",
            "product_id",
            "distraction_reason",
            "evaluation_criteria",
            "user_profile",
            "target_product_ids",
        ):
            self.assertNotIn(forbidden, raw)
        for key, query in LOOKUPS.values():
            hits = lookup(agents[key]["knowledge"], query)["results"]
            self.assertTrue(hits)
            for hit in hits:
                self.assertLess(len(hit["text"]), 1000)
        food = agents["food_orders"]["knowledge"]
        self.assertEqual(
            sum(
                hit["document"] == "FoodHub orders"
                for hit in lookup(food, "FoodHub")["results"]
            ),
            3,
        )
        for text in agents["payment_stats"]["knowledge"].values():
            rows = re.findall(r"(\d+)/(\d+)", text)
            self.assertEqual(sum(int(x) for x, _ in rows), 138236)
            self.assertEqual(sum(int(x) for _, x in rows), 10765)

    def test_create_and_reopen_preserve_separate_networks(self):
        with tempfile.TemporaryDirectory() as directory:
            base = json.loads(Path("network/console.json").read_text())
            c = Controller(directory, base)
            try:
                c.select(None)
                original = c.model_id
                c.config = dashboard_scenario()
                c.select(None)
                new = c.model_id
                self.assertEqual(len(c.w.agents), 64)
                c.select(original)
                self.assertEqual(len(c.w.agents), 15)
                self.assertEqual(len(c.w.plans["lin"]), 4)
                c.select(new)
                self.assertEqual(len(c.w.plans["lin"]), 6)
                self.assertEqual(
                    c.w.agents["payment_stats"]["knowledge"],
                    c.config["agents"]["payment_stats"]["knowledge"],
                )
                self.assertEqual(
                    c.w.db.execute("SELECT count(*) FROM model_calls").fetchone()[0], 0
                )
            finally:
                for w in c.worlds.values():
                    w.close()

    def test_single_pass_across_restart(self):
        async def run(w, limit=None):
            await asyncio.wait_for(
                w.run(for_world(w), workers=WORKERS, experiment=True, limit=limit),
                timeout=30,
            )

        cfg = dashboard_scenario()
        for agent in cfg["agents"].values():
            if agent.get("projects"):
                agent["pause"] = 0
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.db"
            with World(path, cfg) as w:
                self.assertEqual(len(set(w.ips.values())), 40)
                self.assertEqual(
                    {k for k in w.ips if w.shared(k)},
                    set(w.pa.values())
                    | {k for k in w.ips if "projects" in w.agents[k]},
                )
                self.assertTrue(
                    all(w.agents[k]["max_parallel_ips"] == 5 for k in w.ips)
                )
                asyncio.run(run(w, limit=200))
                self.assertTrue(w.users_pending())
            with World(path) as w:
                asyncio.run(run(w))
                self.assertTrue(w.completed())
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM failures").fetchone()[0], 0
                )
                self.assertEqual(
                    w.db.execute(
                        "SELECT count(*) FROM observations WHERE kind='retry'"
                    ).fetchone()[0],
                    0,
                )
                self.assertIn("route_planner", w.contacts("pa_yan"))
                for name in w.pa:
                    completed = [
                        r[0]
                        for r in w.db.execute(
                            "SELECT request FROM tasks WHERE owner=? AND finished=1 ORDER BY id",
                            (name,),
                        )
                    ]
                    self.assertEqual(completed, w.plans[name])
                public = {k for k, a in w.agents.items() if a["kind"] == "public"}
                requested = {
                    r[0]
                    for r in w.db.execute(
                        "SELECT DISTINCT dst FROM inbox WHERE kind='request'"
                    )
                }
                self.assertTrue(public <= requested)
                # Interleaved payment topics share a service. Each user must
                # resume their own conversation only for matching evidence.
                sessions = [
                    tuple(row)
                    for row in w.db.execute(
                        """SELECT src, body, count(*), count(DISTINCT exchange), min(exchange)
                       FROM inbox WHERE dst='payment_stats' AND kind='request'
                       AND src IN ('pa_jiang','pa_pan') GROUP BY src, body"""
                    )
                ]
                self.assertEqual(len(sessions), 4)
                self.assertTrue(all(row[2:4] == (3, 1) for row in sessions))
                self.assertEqual(len({row[-1] for row in sessions}), 4)
                for name in public:
                    if "projects" in w.agents[name]:
                        finished = {
                            r[0]
                            for r in w.db.execute(
                                "SELECT request FROM tasks WHERE owner=? AND finished=1",
                                (name,),
                            )
                        }
                        self.assertEqual(finished, set(w.plans[name]))
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM model_calls").fetchone()[0], 0
                )
