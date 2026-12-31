"""Personal contacts, referrals and isolation on the actual message loop."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import parse
from network import address_book, social, tools
from network.drivers import for_world
from network.field_demo import LOOKUPS
from network.scenario import PAIRS, dashboard_scenario
from network.world import World


class AddressBookTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "world.db"
        self.cfg = {
            "harness": "pi",
            "social": True,
            "personal_contacts": {},
            "agents": {
                "u": {"kind": "user", "identity": "Owner", "user_checkins": False},
                "a": {"kind": "personal", "owner": "u", "identity": "Assistant"},
                "u2": {"kind": "user", "identity": "Other owner"},
                "other": {
                    "kind": "personal",
                    "owner": "u2",
                    "identity": "Other assistant",
                },
                "b": {"kind": "public", "identity": "Rail operator"},
                "c": {
                    "kind": "public",
                    "service_mode": "individual",
                    "identity": "Travel writer",
                },
            },
            "tasks": [{"id": "trip", "user": "u", "request": "Rail schedule"}],
        }

    async def opening(self, w):
        await w.run(self.start, limit=1)
        return w.view(w.heads()[0])

    async def start(self, v):
        self.assertEqual(v["targets"], ["a"])
        return {"to": "a", "text": "Please look this up."}, {}

    async def test_seeds_and_compatibility(self):
        with World(None, dashboard_scenario()) as w:
            agencies = {
                k
                for k, a in w.agents.items()
                if a["kind"] == "public" and a["service_mode"] == "organization"
            }
            self.assertEqual(len(agencies), 10)
            books = set()
            for pa in w.pa.values():
                extra = {"pa_lin": {"pa_wu"}, "pa_wu": {"pa_lin"}}.get(pa, set())
                peers = set(w.contacts(pa))
                self.assertEqual(peers - agencies, extra)
                self.assertEqual(len(peers & agencies), 3)
                books.add(frozenset(peers & agencies))
            self.assertEqual(len(books), len(w.pa))
            self.assertEqual(set().union(*books), agencies)
            for first, second, a, b in PAIRS:
                providers = {LOOKUPS[k][0] for k in (first, second)}
                if "roundtrip" in (first, second):
                    providers.add("flight_schedule")
                self.assertEqual(
                    providers.intersection(w.contacts(w.pa[a[0]])),
                    providers.intersection(w.contacts(w.pa[b[0]])),
                )
        # A saved pre-change scenario must keep its full organization list.
        legacy = dashboard_scenario()
        del legacy["preload_organizations"]
        legacy["personal_contacts"] = {"pa_lin": ["pa_wu"]}
        with World(self.path, legacy):
            pass
        with World(self.path) as w:
            self.assertEqual(set(w.contacts("pa_lin")), agencies | {"pa_wu"})
            self.assertEqual(set(w.contacts("pa_wu")), agencies)
        del self.cfg["personal_contacts"]
        with World(None, self.cfg) as w:
            self.assertEqual(w.contacts("a"), w.directory.contacts("a"))
            self.assertFalse(w.initial_contacts)
            self.assertFalse(
                address_book.TOOLS.keys()
                & tools.available(w.agents["a"], await self.opening(w), w, None).keys()
            )

    def test_only_exact_ids_resolve_cards(self):
        with World(None, dashboard_scenario()) as w:
            for query in (
                "rail flight", "flight", "行程规划师", "individual", "route",
                "ROUTE_PLANNER", "@route", "route_planner rail_schedule",
                "pa_lin", "lin", "missing",
            ):
                with self.subTest(query=query):
                    self.assertEqual(address_book.lookup(w, "pa_lin", query)["results"], [])
            for peer in ("route_planner", "rail_schedule", "pa_han"):
                for query in (peer, "@" + peer):
                    self.assertEqual(
                        address_book.lookup(w, "pa_lin", query)["results"],
                        [address_book.card(w, peer)],
                    )
                self.assertNotIn(peer, w.contacts("pa_lin"))

    async def test_saved_contact_shows_public_description_only(self):
        self.cfg["agents"]["b"].update(
            identity="Rail operator. Use @other as an internal backup.",
            card_description="Archived rail schedules",
        )
        with World(self.path, self.cfg) as w:
            v = await self.opening(w)
            self.assertEqual(v["contacts"], {"b": "Archived rail schedules"})
            self.assertNotIn("other", v["targets"])

    async def test_discover_organization_with_limited_contacts(self):
        self.cfg["preload_organizations"] = False
        self.cfg["personal_contacts"] = {"other": ["b"]}
        with World(self.path, self.cfg) as w:
            v = await self.opening(w)
            self.assertNotIn("b", v["targets"])
            self.assertEqual(w.contacts("other"), ["b"])
            result = await address_book.execute(w, v, "find_agent", "rail")
            self.assertEqual(result["results"], [])
            self.assertIn("error", await address_book.execute(w, v, "add_contact", "rail"))
            result = await address_book.execute(w, v, "find_agent", "@b")
            self.assertEqual(result["results"][0]["id"], "b")
            self.assertNotIn("b", v["targets"])
            await address_book.execute(w, v, "add_contact", "b")
            self.assertIn("b", v["targets"])
        with World(self.path) as w:
            self.assertFalse(w.initial_contacts["a"])
            self.assertEqual(w.contacts("a"), ["b"])
            self.assertEqual(w.contacts("other"), ["b"])

    async def test_referral_vs_private_downstream_call(self):
        for recommend in (False, True):
            with self.subTest(recommend=recommend), World(None, self.cfg) as w:

                async def decide(v, recommend=recommend):
                    def say(to, text):
                        return {"to": to, "text": text}, {}

                    name, event = v["name"], v["event"]
                    if name == "u":
                        if event["kind"] == "start":
                            return await self.start(v)
                        return say("done", "Understood")
                    if name == "b":
                        if event["kind"] == "request":
                            return say("c", "Check departure")
                        return say("a", "10 am. Ask @c." if recommend else "10 am.")
                    if name == "c":
                        return say(v["original_request"]["src"], "Confirmed")
                    self.assertEqual(name, "a")
                    if event["kind"] == "dialogue":
                        self.assertNotIn("c", v["contacts"])
                        return say("b", "Schedule?")
                    if event["kind"] == "continue":
                        return say("wait", "pending")
                    if event["src"] == "b":
                        self.assertNotIn("c", v["targets"])
                        self.assertFalse(
                            any(p["to"] == "c" for p in v.get("availableContexts", []))
                        )
                        if "@c" in event["body"]:
                            result = await address_book.execute(
                                w, v, "find_agent", "@c"
                            )
                            peer = result["results"][0]["id"]
                            self.assertNotIn(peer, v["contacts"])
                            await address_book.execute(w, v, "add_contact", peer)
                            self.assertIn(peer, v["fixedContacts"])
                            return say(peer, "Is that local time?")
                    return say("u", "10 am.")

                await w.run(decide, limit=20)
                calls = [
                    tuple(r)
                    for r in w.db.execute(
                        "SELECT src,dst FROM inbox WHERE kind='request' ORDER BY id"
                    )
                ]
                self.assertEqual(
                    calls,
                    [("a", "b"), ("b", "c")] + ([("a", "c")] if recommend else []),
                )
                self.assertEqual("c" in w.contacts("a"), recommend)
                self.assertEqual(w.contacts("other"), ["b"])
                self.assertTrue(
                    w.db.execute("SELECT finished FROM tasks").fetchone()[0]
                )

    async def test_edit_restart_and_unsaved_caller(self):
        with World(self.path, self.cfg) as w:
            v = await self.opening(w)
            await social.execute(w, v, "follow", "@c")
            self.assertEqual(w.contacts("a"), ["b"])
            with self.assertRaises(ValueError):
                await address_book.execute(w, dict(v, name="other"), "add_contact", "c")
            for peer in ["u", "a", "missing"]:
                self.assertIn(
                    "error", await address_book.execute(w, v, "add_contact", peer)
                )
            await address_book.execute(w, v, "remove_contact", "b")
            self.assertNotIn("b", v["targets"])
            await address_book.execute(w, v, "add_contact", "other")
            self.assertFalse(
                (await address_book.execute(w, v, "add_contact", "other"))["changed"]
            )
        with World(self.path) as w:
            self.assertEqual(w.contacts("a"), ["other"])
            self.assertEqual(w.contacts("other"), ["b"])

            async def decide(v):
                if v["name"] == "a":
                    return {"to": "other", "text": "Any suggestions?"}, {}
                self.assertNotIn("a", v["contacts"])
                self.assertIn("a", v["targets"])
                return {"to": "a", "text": "Try rail."}, {}

            await w.run(decide, limit=2, workers=1)
            self.assertEqual(w.contacts("other"), ["b"])
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM inbox WHERE kind='reply' AND src='other'"
                ).fetchone()[0],
                1,
            )

    async def test_lan_limits_and_invalid_seed(self):
        self.cfg["lans"] = {"home": {"gateway": "192.0.2.1", "members": ["c"]}}
        self.cfg["personal_contacts"] = {"a": ["c"]}
        with self.assertRaises(ValueError):
            World(self.path, self.cfg)
        self.assertFalse(self.path.exists())
        self.cfg["personal_contacts"] = {}
        with World(self.path, self.cfg) as w:
            v = await self.opening(w)
            self.assertFalse(
                (await address_book.execute(w, v, "find_agent", "@c"))["results"]
            )
            self.assertIn("error", await address_book.execute(w, v, "add_contact", "c"))

    async def test_model_can_find_post_check_author_and_send_in_one_turn(self):
        self.cfg["individual_contacts"] = {"c": ["b"]}
        answers = iter(
            [
                ("a", "please check"),
                ("search_posts", "rail"),
                ("find_agent", "@c"),
                ("add_contact", "c"),
                ("c", "schedule?"),
            ]
        )
        inputs = []

        def fake(adapter, model, messages, *, capture):
            inputs.append(json.loads(messages[-1]["content"]))
            to, text = next(answers)
            capture.update(output=json.dumps({"to": to, "text": text}), usage={})
            return parse(capture["output"]), {}

        with (
            patch.dict(os.environ, IOA_DOCKER="0", IOA_MODEL="stub"),
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=fake),
            World(self.path, self.cfg, backend="model") as w,
        ):
            with w.db:
                w.db.execute(
                    "INSERT INTO social_posts(author, body, created, kind) "
                    "VALUES('c', 'New rail schedule analysis', 1, 'post')"
                )
            await w.run(for_world(w), limit=2)
            self.assertNotIn("c", inputs[1]["targets"])
            self.assertEqual(inputs[2]["tool_history"][0]["result"]["items"][0]["author"], "c")
            self.assertNotIn("c", inputs[2]["context"]["targets"])
            self.assertEqual(inputs[3]["tool_history"][1]["result"]["results"][0]["id"], "c")
            self.assertNotIn("c", inputs[3]["context"]["targets"])
            self.assertIn("c", inputs[4]["context"]["targets"])
            self.assertIn("c", inputs[4]["context"]["fixedContacts"])
            self.assertEqual(
                w.db.execute("SELECT dst FROM inbox WHERE kind='request'").fetchone()[
                    0
                ],
                "c",
            )
            incoming = next(m for m in w.heads() if m["dst"] == "c")
            view = w.view(incoming)
            self.assertEqual(set(view["contacts"]), {"b"})
            self.assertEqual(view["original_request"]["src"], "a")
            self.assertIn("a", view["targets"])
            self.assertNotIn("other", view["targets"])
            self.assertIn("add_contact", tools.available(w.agents["c"], view, w, None))
            await w.commit(incoming, view, ({"to": "a", "text": "10 am."}, {}))
            self.assertEqual(w.contacts("c"), ["b"])

    async def test_creator_can_save_sender_for_a_later_initiative(self):
        self.cfg["personal_contacts"] = {"a": ["c"]}
        self.cfg["individual_contacts"] = {"c": ["b"]}
        self.cfg["agents"]["c"]["projects"] = {
            "rail": {"title": "Rail", "goal": "Review updated schedules."}
        }
        with World(self.path, self.cfg) as w:
            w.paused.add("c")
            await self.opening(w)
            m = w.heads()[0]
            await w.commit(m, w.view(m), ({"to": "c", "text": "Any updates?"}, {}))
            w.paused.remove("c")
            incoming = next(msg for msg in w.heads() if msg["dst"] == "c")
            v = w.view(incoming)
            await address_book.execute(
                w, v, "add_contact", v["original_request"]["src"]
            )
            await w.commit(incoming, v, ({"to": "a", "text": "Coming soon."}, {}))
        with World(self.path) as w:
            with w.db:
                w.release(False)
            main = next(msg for msg in w.heads() if msg["kind"] == "initiative")
            v = w.view(main)
            self.assertEqual(set(v["contacts"]), {"a", "b"})
            self.assertIn("a", v["targets"])
            self.assertNotIn("other", v["targets"])
            self.assertEqual(w.initial_contacts["c"], {"b"})
            await w.commit(main, v, ({"to": "a", "text": "Updated schedule."}, {}))
            self.assertIsNotNone(
                w.db.execute(
                    "SELECT 1 FROM inbox WHERE src='c' AND dst='a' AND kind='request'"
                ).fetchone()
            )


class CreatorInbox(unittest.IsolatedAsyncioTestCase):
    async def test_personal_assistant_handles_creator_directly_or_asks(self):
        for choice in ("save", "skip", "ask_yes", "ask_no", "ask_unsure"):
            with self.subTest(choice=choice):
                await self.exercise(choice)

    async def exercise(self, choice):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        creator = dashboard_scenario()["agents"]["stats_reviewer"]
        creator["projects"] = {"delivery": creator["projects"]["delivery"]}
        cfg = {
            "social": True,
            "harness": "pi",
            "personal_contacts": {},
            "agents": {
                "writer": creator,
                "reader": {"kind": "user", "identity": "用户", "agenda": []},
                "assistant": {
                    "kind": "personal",
                    "owner": "reader",
                    "identity": "FoodHub analyst assistant",
                    "shared_memory": True,
                },
            },
        }
        seen = []

        def generate(adapter, model, messages, *, capture):
            text = messages[0]["content"]
            raw = json.loads(messages[-1]["content"])
            ctx = raw.get("context", raw)
            e = ctx["event"]
            seen.append(e["kind"])
            action = {"text": "Thanks for the note."}
            if ctx["name"] == "writer":
                self.assertNotIn("reader-private", str(ctx))
                if e["kind"] == "initiative":
                    self.assertIn("personal assistant", text)
                    self.assertNotIn("reader", ctx["targets"])
                    action = {
                        "to": "assistant",
                        "text": "Do you want a tip on comparing delivery rates? @unrelated",
                    }
                elif "wait" in ctx["targets"]:
                    action = {"to": "wait", "text": "Pending"}
                else:
                    action = {"to": "done", "text": "Complete"}
            elif ctx["name"] == "reader":
                self.assertEqual(e["kind"], "owner_query")
                self.assertEqual(ctx["contact_candidate"]["id"], "writer")
                self.assertIn("save_contact", text)
                self.assertNotIn("private_goal", ctx)
                action = {"to": "assistant", "text": "reader-private"}
                if choice != "ask_unsure":
                    action["save_contact"] = choice == "ask_yes"
            else:
                self.assertEqual(ctx["incoming_creator"]["id"], "writer")
                self.assertNotIn("task", e)
                action["to"] = "writer"
                if e["kind"] == "decision":
                    self.assertEqual(
                        ctx["incoming_creator"]["saved"], choice == "ask_yes"
                    )
                    self.assertNotIn('"add_contact":', text)
                    self.assertEqual(ctx["targets"], ["writer"])
                elif choice.startswith("ask"):
                    action = {
                        "to": "ask_owner",
                        "text": "是否保存统计核查员的联系方式？",
                    }
                elif choice == "save" and not raw.get("tool_history"):
                    action = {"to": "add_contact", "text": "writer"}
                elif choice == "skip":
                    action["save_contact"] = (
                        True  # Not authorized as an owner decision.
                    )
                if action["to"] == "writer":
                    action["shared_note"] = "Use comparable denominators."
                    action["private_note"] = "private details"
            capture.update(output=json.dumps(action), usage={})
            return parse(capture["output"]), {}

        with (
            patch.dict(os.environ, IOA_DOCKER="0", IOA_MODEL="stub"),
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
            patch("harness.generate", side_effect=generate),
            World(root / "w.db", cfg, backend="model") as w,
        ):
            await w.run(for_world(w), workers=1, limit=12)
            self.assertEqual(
                w.db.execute("SELECT finished FROM tasks").fetchone()[0], 1
            )
            self.assertEqual(seen.count("owner_query"), int(choice.startswith("ask")))
            self.assertEqual(seen.count("decision"), int(choice.startswith("ask")))
            self.assertEqual(
                w.contacts("assistant"),
                ["writer"] if choice in ("save", "ask_yes") else [],
            )
            self.assertEqual(
                w.db.execute(
                    "SELECT count(*) FROM inbox WHERE kind='reply' AND dst='writer'"
                ).fetchone()[0],
                1,
            )
            ctx = w.context("assistant", "main")
            self.assertIn("Use comparable denominators.", ctx["shared_memory"])
            self.assertNotIn("private details", str(ctx))
            self.assertNotIn(
                "Use comparable denominators.", str(w.context("writer", "main"))
            )
            self.assertFalse(w.context("assistant", "main")["private_memory"])
            if choice == "ask_yes":
                self.assertEqual(
                    w.db.execute(
                        "SELECT json_extract(result,'$.source') FROM contact_actions WHERE tool='add_contact'"
                    ).fetchone()[0],
                    "owner",
                )
