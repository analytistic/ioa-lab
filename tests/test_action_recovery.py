"""Regression cases from the first multi-user model pilot. No external calls."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import parse
from network.api import Controller
from network.drivers import for_world
from network.storage import record_failure
from network.world import World
from studies.audience.check_recovery import summarize
from transport import complete


class Recovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "run.db"
        self.cfg = {
            "harness": "pi",
            "agents": {
                "u": {
                    "kind": "user",
                    "identity": "用户",
                    "agenda": [],
                    "user_checkins": False,
                },
                "pa": {"kind": "personal", "owner": "u", "identity": "assistant"},
                "service": {"kind": "public", "identity": "provider"},
            },
        }
        self.enterContext(patch.dict(os.environ, IOA_MODEL="stub", IOA_DOCKER="0"))
        self.enterContext(patch("shutil.which", return_value="node"))
        self.enterContext(patch("pathlib.Path.exists", return_value=True))

    def test_no_ambiguous_actions(self):
        self.assertEqual(parse('{"to":"silent","text":""}')["text"], "")
        self.assertEqual(
            parse('{"to":"list_tasks","text":"a","pageToken":"next"}')["pageToken"],
            "next",
        )
        for text in (
            '{"to":"pa","to":"done","text":"x"}',
            '{"to":"","text":"ok"}',
            '{"to":"pa","text":""}',
            '{"to":"silent","text":null}',
            '{"to":"silent","text":""}{"to":"pa","text":"oops"}',
            'example: {"to":"python","text":"print(1)"}',
        ):
            with self.assertRaises(ValueError):
                parse(text)

    @patch.dict(os.environ, IOA_BASE_URL="http://127.0.0.1:9999", IOA_API_KEY="stub")
    @patch("transport.subprocess.run")
    def test_provider_format(self, run):
        complete({"model": "hy4", "messages": [], "stream": True})
        self.assertIn("json_object", run.call_args.kwargs["input"])
        complete(
            {"model": "hy4", "messages": [], "response_format": {"type": "json_schema"}}
        )
        self.assertIn("json_schema", run.call_args.kwargs["input"])
        self.assertNotIn("json_object", run.call_args.kwargs["input"])
        complete({"model": "other", "messages": []})
        self.assertNotIn("response_format", run.call_args.kwargs["input"])

    async def test_empty_silence_only_during_check_in(self):
        self.cfg["agents"]["u"]["user_checkins"] = True

        async def step(v):
            if v["role"] == "user":
                if v["event"]["kind"] == "check_in":
                    return parse('{"to":"silent","text":""}'), {}
                return {
                    "to": "pa" if v["event"]["kind"] == "start" else "done",
                    "text": "ok",
                }, {}
            if v["event"]["kind"] == "dialogue":
                return {"to": "read", "text": "facts"}, {}
            return {"to": "wait" if v["pending"] else "u", "text": "ok"}, {}

        with World(self.path, self.cfg) as w:
            w.add({"id": "one", "user": "u", "request": "A"})
            m = w.heads()[0]
            with self.assertRaises(ValueError):
                await w.commit(m, w.view(m), ({"to": "silent", "text": ""}, {}))
            await w.run(step, limit=12)
            self.assertEqual(
                w.db.execute("select sum(finished) from tasks").fetchone()[0], 1
            )
            self.assertEqual(
                w.db.execute(
                    "select count(*) from inbox where kind='check_in'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                w.db.execute("select count(*) from inbox where src='u'").fetchone()[0],
                1,
            )

    async def test_queued_closed_delivery_does_not_block_next_start(self):
        with World(self.path, self.cfg) as w:
            w.add({"id": "old", "user": "u", "request": "A"})
            w.db.execute("update tasks set finished=1 where id='old'")
            w.send("old", "pa", "u", "late answer", "dialogue")
            w.add({"id": "next", "user": "u", "request": "B"})
        with World(self.path) as w:
            self.assertEqual(
                [(m["task"], m["kind"]) for m in w.heads()], [("next", "start")]
            )
            self.assertIsNotNone(
                w.db.execute(
                    "select 1 from inbox where body='late answer' and processed is null"
                ).fetchone()
            )

    def test_dashboard_only_shows_live_retries(self):
        controller = Controller(self.path.parent, self.cfg)
        with controller.w as w:
            w.add({"id": "first", "user": "u", "request": "A"})
            first = w.heads()[0]
            record_failure(w.db, first["id"], ValueError())
            record_failure(w.db, first["id"], ValueError())

            def user():
                return next(n for n in controller.state(0)["nodes"] if n["id"] == "u")

            self.assertEqual(
                user()["retries"],
                [{"msg": first["id"], "error": "ValueError", "attempts": 2}],
            )
            w.db.execute("UPDATE tasks SET finished=1")
            w.add({"id": "next", "user": "u", "request": "B"})
            self.assertEqual(user()["queue"], 1)
            self.assertEqual(user()["failed"], 0)
            self.assertEqual(user()["retries"], [])

    async def test_parallel_clarification_without_early_delivery(self):
        with World(self.path, self.cfg) as w:
            w.add({"id": "test", "user": "u", "request": "A"})

            async def act(dst, to):
                m = next(m for m in w.heads() if m["dst"] == dst)
                view = w.view(m)
                self.assertIn(to, view["targets"])
                with w.db:
                    await w.commit(m, view, ({"to": to, "text": "ok"}, {}))
                return view

            await act("u", "pa")
            await act("pa", "service")
            wait = await act("pa", "clarify")
            self.assertNotIn("u", wait["targets"])
            self.assertIn("service", wait["pending"])
            await act("service", "pa")
            pending = await act("pa", "wait")
            self.assertNotIn("clarify", pending["targets"])
            self.assertNotIn("u", pending["targets"])
            await act("u", "pa")
            await act("pa", "u")
            await act("u", "done")
            self.assertFalse(w.heads())

    async def test_recovery_feedback_and_tool_history_survive_restart(self):
        outputs = iter(
            [
                '{"to":"pa","text":"hi"}',
                '{"to":"memory_search","text":"rules"}',
                '{"to":"read","text":"a"}{"to":"read","text":"b"}',
                '{"to":"final","text":"discarded"}',
                '{"to":"u","text":"ok"}',
            ]
        )

        def fake(adapter, model, messages, *, capture):
            capture.update(output=next(outputs), usage={})
            return parse(capture["output"]), {}

        with (
            patch("harness.generate", side_effect=fake),
            patch("network.tools.execute", return_value={"answer": "cache"}) as run,
        ):
            with World(self.path, self.cfg, backend="model") as w:
                w.add({"id": "test", "user": "u", "request": "A"})
                with self.assertRaises(ValueError):
                    await w.run(for_world(w), limit=2)
            with World(self.path) as w:
                with self.assertRaises(ValueError):
                    await w.run(for_world(w), limit=1)
                await w.run(for_world(w), limit=1)
                prompts = [
                    json.loads(r[0])
                    for r in w.db.execute("select prompt from model_calls order by id")
                ]
                self.assertIn("previous output", prompts[-2][0]["content"].lower())
                self.assertIn("destination", prompts[-1][0]["content"])
                self.assertNotIn("discarded", str(prompts[-1]))
                self.assertIn("cache", prompts[-1][-1]["content"])
                self.assertEqual(run.await_count, 1)
                self.assertEqual(
                    summarize(w.db),
                    {
                        "calls": 5,
                        "attempts": 4,
                        "outcomes": {
                            "committed": 2,
                            "JSONDecodeError": 1,
                            "ValueError": 1,
                        },
                    },
                )
                self.assertEqual(
                    w.db.execute(
                        "select count(*) from inbox where src='pa'"
                    ).fetchone()[0],
                    1,
                )

    async def test_further_tools_and_peer_contact_after_three_calls(self):
        def fake(adapter, model, messages, *, capture):
            payload = json.loads(messages[1]["content"])
            view = payload.get("context", payload)
            role = view["role"]
            kind = view["event"]["kind"]
            n = len(payload.get("tool_history", []))
            if role == "user":
                dst = "pa" if kind == "start" else "done"
            elif kind in ("dialogue", "request"):
                self.assertIn("memory_search", messages[0]["content"])
                self.assertNotIn("No more model tools", messages[0]["content"])
                if n < 6:
                    dst = "memory_search"
                else:
                    dst = "service" if role == "personal" else "pa"
            else:
                dst = "wait" if view["pending"] else "u"
            capture.update(
                output=json.dumps({"to": dst, "text": f"query {n}"}), usage={}
            )
            return parse(capture["output"]), {}

        with (
            patch("harness.generate", side_effect=fake),
            World(self.path, self.cfg, backend="model") as w,
        ):
            w.add({"id": "test", "user": "u", "request": "review"})
            await w.run(for_world(w), limit=10)
            by_actor = dict(
                w.db.execute(
                    "SELECT actor,max(step) FROM model_calls WHERE status='committed' GROUP BY actor"
                )
            )
            self.assertEqual(by_actor, {"pa": 6, "service": 6, "u": 0})
            self.assertEqual(
                w.db.execute("SELECT finished FROM tasks").fetchone()[0], 1
            )
