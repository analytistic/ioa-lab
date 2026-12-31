"""Social interactions go through tools, not a network actor or the monitoring API."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import parse
from network import social, tools
from network.api import Controller
from network.drivers import for_world
from network.experiments import ExperimentError
from network.scenario import dashboard_scenario
from network.world import World


class SocialTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / "world.db"
        self.cfg = {
            "harness": "pi",
            "social": True,
            "agents": {
                "user_a": {"kind": "user", "identity": "User", "agenda": []},
                "alice": {
                    "kind": "personal",
                    "owner": "user_a",
                    "identity": "Personal",
                },
                "agency": {"kind": "public", "identity": "Public service"},
                "creator": {
                    "kind": "public",
                    "identity": "Writer",
                    "service_mode": "individual",
                },
            },
        }
        self.w = self.enterContext(World(None, self.cfg))
        self.w.add({"id": "private-task", "user": "user_a", "request": "private goal"})
        self.views = {"user_a": self.w.view(self.w.heads()[0])}
        for actor in self.w.ips:
            with self.w.db:
                mid = self.w.send(
                    "private-task", "system", actor, "private body", "continue"
                )
            self.views[actor] = {
                "role": self.w.agents[actor]["kind"],
                "name": actor,
                "event": {"id": mid, "kind": "continue"},
            }

    async def use(self, actor, op, text):
        node, v = self.w.agents[actor], self.views[actor]
        allowed = tools.available(node, v, self.w, None)
        return await tools.execute(
            {"to": op, "text": text, "author": "other"}, allowed, node, v, self.w, None
        )

    async def test_only_agents_and_authenticated_identity(self):
        for actor, view in self.views.items():
            available = tools.available(self.w.agents[actor], view, self.w, None)
            if actor == "user_a":
                self.assertFalse(available)
            else:
                self.assertTrue(set(social.TOOLS) <= available.keys())
        with self.assertRaises(ValueError):
            await self.use("user_a", "publish_post", "Should not work")
        with self.assertRaises(ValueError):
            await social.execute(
                self.w,
                dict(self.views["alice"], name="creator"),
                "publish_post",
                "spoof",
            )
        for name in ("user_a", "alice", "unknown"):
            self.assertIn("error", await self.use("alice", "follow", name))
        self.assertIn("error", await self.use("creator", "publish_post", "x" * 801))
        self.assertIn("error", await self.use("creator", "like", "#999"))
        self.assertIn("error", await self.use("creator", "comment", "#1"))
        self.assertIn("error", await self.use("creator", "browse_posts", "bad"))
        self.assertEqual(social.stats(self.w.db)["posts"], 0)

    async def test_official_intro_is_searchable_and_not_an_agent_action(self):
        self.cfg["official_posts"] = {
            "agency": "基金监管资料处 · @agency. Private fund governance.",
            "creator": "基金监管观察者 · @creator. Independent analyst.",
        }
        with World(self.path, self.cfg, backend="model") as w:
            self.assertEqual(social.map_activity(w.db)["recent"], [])
            self.assertEqual(social.stats(w.db)["official"], 2)
            self.assertEqual(social.stats(w.db)["posts"], 0)
            self.assertEqual(social.stats(w.db)["reads"], 0)
            posts = social.inspect(w.db, {"section": "official", "q": "基金监管"})
            self.assertEqual(
                {p["author"] for p in posts["items"]}, {"agency", "creator"}
            )
            self.assertEqual(social.stats(w.db)["reads"], 0)
            w.add({"id": "study", "user": "user_a", "request": "help"})
            with w.db:
                msg = w.send("study", "user_a", "alice", "help", "dialogue")
            view = {"name": "alice", "event": {"id": msg}}
            hit = await social.execute(w, view, "search_posts", "fund")
            self.assertEqual([p["author"] for p in hit["items"]], ["agency"])
            directory = await social.execute(w, view, "browse_posts", "official")
            self.assertEqual(len(directory["items"]), 2)
            self.assertEqual(social.stats(w.db)["reads"], 3)
        with World(self.path) as resumed:
            self.assertEqual(social.stats(resumed.db)["official"], 2)
            self.assertEqual(social.stats(resumed.db)["posts"], 0)

    def test_official_entries_must_only_cover_public_agents(self):
        self.cfg["official_posts"] = {"alice": "Personal"}
        with self.assertRaisesRegex(ValueError, "official post"):
            World(self.path, self.cfg, backend="model")

    async def test_follow_search_repost_discussion_and_exposures(self):
        use = self.use
        post = await use("creator", "publish_post", "Check the rail archive.")
        self.assertEqual(post["id"], 1)
        self.assertEqual((await use("alice", "browse_posts", "following"))["items"], [])
        await use("alice", "follow", "@creator")
        posts = await use("alice", "browse_posts", "following")
        self.assertEqual(posts["items"][0]["author"], "creator")
        self.assertNotIn("private", json.dumps(posts))
        self.assertEqual(
            (await use("agency", "search_posts", "Archive RAIL"))["items"],
            posts["items"],
        )
        for op, text in [
            ("like", "#1"),
            ("comment", "#1 Which year?"),
            ("repost", "1"),
        ]:
            first = await use("agency", op, text)
            self.assertEqual(first, await use("agency", op, text))
        feed = await use("alice", "browse_posts", "@agency")
        self.assertEqual(len(feed["items"]), 1)
        item = feed["items"][0]
        self.assertEqual(
            (item["original_author"], item["reposts"], item["comments"], item["likes"]),
            ("creator", 1, 1, 1),
        )
        discussion = await use("alice", "browse_posts", "#" + str(item["id"]))
        self.assertEqual(discussion["post"]["id"], 1)
        self.assertEqual(discussion["items"][0]["body"], "Which year?")
        snap = social.stats(self.w.db)
        self.assertEqual(
            set(social.inspect(self.w.db, {"post": 1})["readers"]), {"agency", "alice"}
        )
        self.assertEqual(snap, social.stats(self.w.db))
        await use("agency", "unlike", "#1")
        await use("alice", "unfollow", "creator")
        self.assertEqual(social.stats(self.w.db)["likes"], 0)
        self.assertEqual((await use("alice", "browse_posts", "following"))["items"], [])

    async def test_map_shows_directions_and_no_private_content(self):
        await self.use("agency", "publish_post", "Rail availability")
        await self.use("agency", "comment", "#1 Public note")
        await self.use("alice", "search_posts", "missing-query")
        await self.use("alice", "browse_posts", "#1")
        await self.use("creator", "repost", "#1")
        await self.use("creator", "comment", "#999 invalid")
        before = social.stats(self.w.db)
        data = social.map_activity(self.w.db)
        self.assertEqual(data["posts"], 1)
        self.assertEqual(
            [(e["actor"], e["tool"], e["returned"]) for e in data["recent"]],
            [
                ("creator", "repost", 0),
                ("alice", "browse_posts", 1),
                ("alice", "search_posts", 0),
                ("agency", "comment", 0),
                ("agency", "publish_post", 0),
            ],
        )
        self.assertTrue(
            all(set(e) == {"actor", "tool", "returned", "id"} for e in data["recent"])
        )
        self.assertEqual(before, social.stats(self.w.db))
        for n in range(52):
            await self.use("alice", "search_posts", f"not-public-{n}")
        self.assertEqual(len(social.map_activity(self.w.db)["recent"]), 48)

    async def test_concurrent_tools_and_pagination(self):
        await asyncio.gather(
            *(self.use("creator", "publish_post", f"public {i}") for i in range(25))
        )
        first = await self.use("alice", "search_posts", "public")
        second = await social.execute(
            self.w,
            self.views["alice"],
            "search_posts",
            "public",
            first["nextPageToken"],
        )
        self.assertEqual(
            [p["id"] for p in first["items"] + second["items"]], list(range(25, 15, -1))
        )
        a = social.inspect(self.w.db, {})
        b = social.inspect(self.w.db, {"cursor": a["items"][-1]["id"]})
        self.assertTrue(a["more"])
        self.assertFalse(b["more"])
        self.assertEqual(len({p["id"] for p in a["items"] + b["items"]}), 25)
        self.assertEqual(social.inspect(self.w.db, {"q": "' OR 1=1 --"})["items"], [])
        await asyncio.gather(
            *(self.use("alice", "publish_post", "same") for _ in range(5))
        )
        self.assertEqual(social.stats(self.w.db)["posts"], 26)

    async def test_model_tool_trace_replay_after_restart(self):
        answers = iter(["alice", "publish_post", "invalid", "browse_posts", "user_a"])
        prompts = []

        def fake(adapter, model, messages, *, capture):
            prompts.append(messages)
            dst = next(answers)
            capture.update(
                output=json.dumps(
                    {
                        "to": dst,
                        "text": "latest" if dst == "browse_posts" else "public example",
                    }
                ),
                usage={},
            )
            if dst == "invalid":
                raise ValueError("invalid response")
            return parse(capture["output"]), {}

        with (
            patch.dict(os.environ, IOA_DOCKER="0", IOA_MODEL="stub"),
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=fake),
        ):
            with World(self.path, self.cfg, backend="model") as w:
                w.add({"id": "one", "user": "user_a", "request": "private"})
                with self.assertRaises(ValueError):
                    await w.run(for_world(w), limit=2)
                self.assertEqual(social.stats(w.db)["posts"], 1)
            with World(self.path) as w:
                await w.run(for_world(w), limit=1)
                self.assertEqual(social.stats(w.db)["posts"], 1)
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM social_exposures").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    w.db.execute(
                        "SELECT count(*) FROM observations WHERE kind='tool' AND name='publish_post'"
                    ).fetchone()[0],
                    1,
                )
                self.assertNotIn("publish_post", prompts[0][0]["content"])
                self.assertIn("publish_post", prompts[1][0]["content"])
                payload = json.loads(prompts[3][-1]["content"])
                self.assertEqual(payload["tool_history"][0]["result"]["id"], 1)
                self.assertEqual(
                    json.loads(prompts[-1][-1]["content"])["tool_history"][1]["result"][
                        "items"
                    ][0]["author"],
                    "alice",
                )

    async def test_controller_isolation_and_disabled_snapshot(self):
        c = Controller(self.directory, self.cfg)
        try:
            c.select(None)
            key = c.model_id
            c.w.add({"id": "t", "user": "user_a", "request": "hi"})
            with c.w.db:
                msg = c.w.send("t", "system", "agency", "start", "continue")
            await social.execute(
                c.w,
                {"name": "agency", "event": {"id": msg}},
                "publish_post",
                "Data note",
            )
            self.assertEqual(c.report()["social"]["posts"], 1)
            c.select(None)
            self.assertEqual(c.report()["social"]["posts"], 0)
            with self.assertRaises(ExperimentError):
                await c.inspect({"kind": "social", "view": key})
            c.select(key)
            self.assertEqual(
                (await c.inspect({"kind": "social", "view": key}))["items"][0]["body"],
                "Data note",
            )
            c.config = {**self.cfg, "social": False}
            c.select(None)
            self.assertIsNone(c.state(0)["social"])
            self.assertIsNone(c.state(0)["social_map"])
            self.assertFalse(
                set(social.TOOLS).intersection(
                    tools.available(c.w.agents["alice"], self.views["alice"], c.w, None)
                )
            )
            with self.assertRaises(ExperimentError):
                await c.inspect({"kind": "social", "view": c.model_id})
        finally:
            for w in c.worlds.values():
                w.close()


class DemoTest(unittest.TestCase):
    def test_demo_board(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(folder, dashboard_scenario())
            with c.w as w:
                asyncio.run(w.run(for_world(w), workers=48, experiment=True))
                self.assertTrue(w.completed())
                self.assertEqual(len(w.agents), 64)
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM failures").fetchone()[0], 0
                )
                metrics = c.report()["social"]
                self.assertEqual(c.state(-1)["social_map"]["posts"], metrics["posts"])
                for field in (
                    "posts",
                    "follows",
                    "reads",
                    "comments",
                    "likes",
                    "reposts",
                ):
                    self.assertGreater(metrics[field], 0)
                events = w.db.execute(
                    "SELECT id FROM observations WHERE name='publish_post'"
                ).fetchall()
                detail = asyncio.run(
                    c.inspect({"kind": "event", "view": "fixture", "id": events[0][0]})
                )
                self.assertEqual(detail["result"]["kind"], "post")
                self.assertFalse(list(Path(folder).iterdir()))


class CreatorDecisionTest(unittest.IsolatedAsyncioTestCase):
    async def run_project(self, actions, *, enabled=True):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        creator = dashboard_scenario()["agents"]["route_planner"]
        cfg = {"harness": "pi", "social": enabled, "agents": {"route_planner": creator}}
        prompts = []
        responses = iter(actions)

        def generate(adapter, model, messages, *, capture):
            prompts.append(messages[0]["content"])
            tool, body = next(responses)
            capture.update(output=json.dumps({"to": tool, "text": body}), usage={})
            return parse(capture["output"]), {}

        with (
            patch.dict(os.environ, IOA_MODEL="stub", IOA_DOCKER="0"),
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=generate),
            World(folder / "creator.db", cfg, backend="model") as w,
        ):
            await w.run(for_world(w), limit=1)
            self.assertEqual(
                w.db.execute("SELECT finished FROM tasks").fetchone()[0], 1
            )
            self.assertIn(
                "private report", w.context("route_planner", "main")["private_memory"]
            )
            posts = (
                list(w.db.execute("SELECT author,body FROM social_posts"))
                if enabled
                else []
            )
            return prompts, [tuple(row) for row in posts]

    async def test_creator_can_open_empty_board_or_skip(self):
        prompts, posts = await self.run_project(
            [
                ("publish_post", "Travel note from the timetable."),
                ("done", "private report"),
            ]
        )
        self.assertEqual(posts, [("route_planner", "Travel note from the timetable.")])
        self.assertIn("Posting here is allowed", prompts[0])
        self.assertIn("repeat readers", prompts[0])
        self.assertIn("choose to=publish_post", prompts[0])
        self.assertIn("already on the board", prompts[1])
        self.assertNotIn("choose to=publish_post", prompts[1])
        prompts, posts = await self.run_project([("done", "private report")])
        self.assertEqual(posts, [])
        self.assertIn("skip posting", prompts[0])
        prompts, posts = await self.run_project(
            [("done", "private report")], enabled=False
        )
        self.assertNotIn("publish_post", prompts[0])
        self.assertNotIn("repeat readers", prompts[0])

    async def test_lookup_does_not_block_later_post(self):
        prompts, posts = await self.run_project(
            [("search_posts", term) for term in ("rail", "fare", "train")]
            + [("publish_post", "A timetable example."), ("done", "private report")]
        )
        self.assertIn("decision 4 of at most 20", prompts[3])
        self.assertIn("choose to=publish_post", prompts[3])
        self.assertEqual(posts, [("route_planner", "A timetable example.")])

    async def test_last_decision_closes_the_activity(self):
        prompts, posts = await self.run_project(
            [("search_posts", f"route {i}") for i in range(19)]
            + [("done", "private report")]
        )
        self.assertEqual(len(prompts), 20)
        self.assertIn("publish_post", prompts[-2])
        self.assertIn("decision 20 of at most 20", prompts[-1])
        self.assertNotIn("publish_post", prompts[-1])
        self.assertEqual(posts, [])

    async def test_peer_reply_and_reopen_do_not_reset_decisions(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = {
            "harness": "pi",
            "social": True,
            "agents": {
                "route_planner": dashboard_scenario()["agents"]["route_planner"],
                "peer": {"kind": "public", "identity": "Rail desk"},
            },
        }
        prompts = []

        def generate(adapter, model, messages, *, capture):
            body = json.loads(messages[1]["content"])
            view = body.get("context", body)
            if view["name"] == "peer":
                target = "route_planner"
            else:
                prompts.append(messages[0]["content"])
                k = len(prompts)
                target = {18: "peer", 19: "wait", 20: "done"}.get(k, "search_posts")
            capture.update(
                output=json.dumps({"to": target, "text": f"rail {len(prompts)}"}),
                usage={},
            )
            return parse(capture["output"]), {}

        with (
            patch.dict(os.environ, IOA_MODEL="stub", IOA_DOCKER="0"),
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=generate),
        ):
            path = folder / "creator.db"
            with World(path, cfg, backend="model") as w:
                await w.run(for_world(w), limit=1)
            with World(path) as w:
                await w.run(for_world(w), limit=3)
                self.assertEqual(
                    w.db.execute("SELECT finished FROM tasks").fetchone()[0], 1
                )
                self.assertEqual(len(prompts), 20)
                self.assertIn("decision 19 of at most 20", prompts[-2])
                self.assertIn("decision 20 of at most 20", prompts[-1])
                self.assertNotIn("publish_post", prompts[-1])

    def test_all_creators_have_readers_and_no_conflict(self):
        from network.drivers import prompt

        with World(None, dashboard_scenario()) as w:
            w.release(False)
            focuses = set()
            for msg in w.heads():
                if msg["kind"] != "initiative":
                    continue
                view = w.view(msg)
                node = w.agents[view["name"]]
                focuses.add(node["creator_focus"])
                system = (
                    prompt(view)[0]["content"]
                    + social.POLICY
                    + social.creator_guidance(node, social.TOOLS, [])
                )
                self.assertNotIn("external publication", system)
                self.assertNotIn("or broadcast", system)
                self.assertIn(node["creator_focus"], system)
                self.assertIn("private research log", system)
            self.assertEqual(len(focuses), 6)
