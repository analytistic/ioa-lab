"""Local model double, private learning and restart isolation."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import parse
from network import inspection, user_prompt
from network.drivers import for_world, prompt
from network.world import World


class LearningTrace(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "original.db"
        self.cfg = {
            "harness": "pi",
            "history_limit": 2,
            "agents": {
                "user1": {
                    "kind": "user",
                    "identity": "订餐",
                    "agenda": ["试算", "正式排期"],
                    "user_journal": True,
                    "user_checkins": False,
                },
                "pa": {"kind": "personal", "owner": "user1", "identity": "assistant"},
            },
        }

    def test_only_user_delivery_can_close_with_a_self_report(self):
        for kind in ("start", "clarify", "check_in", "owner_query", "dialogue"):
            view = dict(role="user", identity="销售。", event={"kind": kind})
            text = prompt(view)[0]["content"]
            self.assertIn("都要委托助手", text)
            self.assertEqual("private_goal" in text, kind != "owner_query")
            self.assertEqual("silent" in text, kind == "check_in")
            for outcome in user_prompt.OUTCOMES:
                self.assertEqual(outcome in text, kind == "dialogue")

    async def test_outcomes_advance_agenda_and_preserve_unlabelled_history(self):
        goals = [*user_prompt.OUTCOMES, "legacy"]
        self.cfg["agents"]["user1"].update(agenda=goals, pause=0)

        async def decide(v):
            if v["role"] != "user":
                return {"to": "user1", "text": "这里是已有的材料"}, {}
            if v["event"]["kind"] == "start":
                return parse('{"to":"pa","text":"请核对","outcome":"satisfied"}'), {}
            action = {"to": "done", "text": "这项先到这里"}
            if v["private_goal"] != "legacy":
                action["outcome"] = v["private_goal"]
            return parse(json.dumps(action)), {}

        with World(self.path, self.cfg) as w:
            await w.run(decide, experiment=True)
            self.assertTrue(w.completed())
        with World(self.path) as w:
            self.assertEqual(
                inspection.report(w.db)["user_outcomes"],
                dict.fromkeys(user_prompt.OUTCOMES, 1),
            )
            self.assertEqual(
                [t["outcome"] for t in reversed(inspection.tasks(w.db, {})["items"])],
                [*user_prompt.OUTCOMES, None],
            )
            self.assertIsNone(
                w.db.execute(
                    "SELECT 1 FROM turns WHERE json_extract(action,'$.to')!='done' "
                    "AND json_extract(action,'$.outcome') IS NOT NULL"
                ).fetchone()
            )

    async def test_private_notes_restart_and_fresh(self):
        question = "仍然没搞清楚第三笔未评分的订单"
        correction = "更正，刚才补的分数不能算成真实评价"

        async def decide(v):
            if v["role"] != "user":
                self.assertNotIn(question, str(v))
                self.assertNotIn(correction, str(v))
                return {"to": "user1", "text": "这只是试算"}, {}
            self.assertNotIn("private_note", prompt(v)[0]["content"])
            if v["event"]["kind"] == "start":
                if v["private_goal"] == "正式排期":
                    self.assertEqual(v["private_memory"], [question, correction])
                return {"to": "pa", "text": v["private_goal"]}, {}
            if not v["private_memory"]:
                return {
                    "to": "pa",
                    "text": "这是什么意思？",
                    "private_note": question,
                    "shared_note": "禁止共享",
                }, {}
            return {"to": "done", "text": "我知道了", "private_note": correction}, {}

        with World(self.path, self.cfg) as w:
            await w.run(decide, limit=3)
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM memories").fetchone()[0], 1
            )
        with World(self.path) as w:
            await w.run(decide, limit=20)
            self.assertEqual(
                w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], 2
            )
            self.assertFalse(
                w.db.execute(
                    "SELECT 1 FROM memories WHERE scope!='main' OR actor!='user1'"
                ).fetchone()
            )
            w.snapshot(self.root / "snap.db")
        with World(self.root / "snap.db") as w:
            self.assertIn(correction, w.context("user1", "main")["private_memory"])
        fresh = self.root / "fresh.db"
        args = [sys.executable, "-m", "network", "restart", str(self.path), str(fresh)]
        self.assertEqual(
            (
                await asyncio.to_thread(
                    subprocess.run, args, capture_output=True, check=False
                )
            ).returncode,
            0,
        )
        with World(fresh) as w:
            self.assertEqual(w.plans["user1"], ["试算", "正式排期"])
            self.assertEqual(w.tick, 0)
            self.assertFalse(w.context("user1", "main")["private_memory"])
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0
            )
        self.assertNotEqual(
            (
                await asyncio.to_thread(
                    subprocess.run, args, capture_output=True, check=False
                )
            ).returncode,
            0,
        )

    @patch.dict(os.environ, IOA_MODEL="stub", IOA_DOCKER="0")
    async def test_attempts(self):
        outputs = iter(
            [
                "bad json",
                '{"to":"bad","text":"oops"}',
                '{"to":"pa","text":"好","private_note":"待确认"}',
            ]
        )

        def fake(adapter, model, messages, *, capture):
            capture.update(output=next(outputs), usage={"total_tokens": 4})
            return parse(capture["output"]), capture["usage"]

        with (
            patch("harness.generate", side_effect=fake),
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
            World(self.path, self.cfg, backend="model") as w,
        ):
            driver = for_world(w)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    await w.run(driver, limit=1)
            await w.run(driver, limit=1)
            rows = list(w.db.execute("SELECT * FROM model_calls ORDER BY id"))
            self.assertEqual(
                [r["status"] for r in rows], ["error", "rejected", "committed"]
            )
            self.assertEqual([r["attempt"] for r in rows], [1, 2, 3])
            self.assertEqual(rows[0]["output"], "bad json")
            self.assertEqual(json.loads(rows[0]["usage"]), {"total_tokens": 4})
            self.assertEqual(rows[2]["turn"], 1)
            self.assertEqual(
                inspection.report(w.db)["user_prompt_versions"][0]["first_call"],
                rows[0]["id"],
            )
            self.assertEqual(
                json.loads(rows[2]["generation"])["user_prompt"], user_prompt.VERSION
            )
            self.assertEqual(json.loads(rows[2]["prompt"])[0]["role"], "system")
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM turns").fetchone()[0], 1
            )
            self.assertNotIn("待确认", str(w.view(w.heads()[0])))
            calls = await asyncio.to_thread(
                subprocess.check_output,
                [
                    sys.executable,
                    "-m",
                    "network",
                    "calls",
                    str(self.path),
                    "--actor",
                    "user1",
                ],
            )
            self.assertEqual(
                [json.loads(line)["attempt"] for line in calls.splitlines()], [1, 2, 3]
            )
