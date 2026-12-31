"""Archive only the user side after a final decision, including across retries."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import parse
from network import owner_journal, user_prompt
from network.drivers import for_world
from network.world import World


class OwnerJournal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "owner.db"
        self.config = {
            "harness": "pi",
            "model": "stub",
            "agents": {
                "u": {
                    "kind": "user",
                    "identity": "用户",
                    "user_journal": True,
                    "user_checkins": False,
                    "agenda": [],
                },
                "pa": {"kind": "personal", "owner": "u", "identity": "助手"},
            },
        }
        self.outputs = []
        self.requests = []

        def fake(adapter, model, messages, *, capture):
            self.requests.append(json.loads(messages[-1]["content"]))
            capture.update(
                output=json.dumps(self.outputs.pop(0), ensure_ascii=False),
                usage={"totalTokens": 1},
            )
            return parse(capture["output"]), capture["usage"]

        self.enterContext(patch.dict(os.environ, IOA_DOCKER="0"))
        self.enterContext(patch("shutil.which", return_value="node"))
        self.enterContext(patch("pathlib.Path.exists", return_value=True))
        self.enterContext(patch("harness.generate", side_effect=fake))
        self.outputs.extend(
            [{"to": "pa", "text": "帮忙核对"}, {"to": "u", "text": "已过初检"}]
        )

    def world(self):
        world = World(self.path, self.config, backend="model")
        world.add({"id": "one", "user": "u", "request": "是否能发布"})
        return world

    async def test_conversation_no_midway_write(self):
        self.config["history_limit"] = 1
        self.outputs[1]["private_note"] = "助手秘密"
        self.outputs.extend(
            [
                {"to": "pa", "text": "初检包含什么？", "private_note": "用户旧字段"},
                {"to": "u", "text": "只查完整性"},
                {
                    "to": "done",
                    "text": "初检只看有没有缺页，不能直接发布。",
                    "outcome": "partial",
                    "private_note": "忽略",
                },
                {
                    "to": "archive",
                    "text": "记忆｜3｜初检包含什么？\n概念｜5｜初检｜只看有没有缺页\n记忆｜5｜不能直接发布。",
                },
            ]
        )
        with self.world() as w:
            await w.run(for_world(w), limit=4)
            self.assertEqual(w.context("u", "main")["private_memory"], [])
            self.assertEqual(len(self.requests), 4)
            self.assertNotIn("用户旧字段", str(self.requests[3]))
        with World(self.path) as w:
            await w.run(for_world(w), limit=1)
            self.assertTrue(w.completed())
            msgs = self.requests[-1]["messages"]
            self.assertEqual(
                [m["text"] for m in msgs],
                [
                    "帮忙核对",
                    "已过初检",
                    "初检包含什么？",
                    "只查完整性",
                    "初检只看有没有缺页，不能直接发布。",
                ],
            )
            self.assertEqual(
                [m["role"] for m in msgs],
                ["用户", "助手", "用户", "助手", "用户结束语"],
            )
            self.assertEqual(set(self.requests[-1]), {"messages"})
            self.assertEqual(
                w.context("u", "main")["private_memory"],
                ["初检包含什么？\n不能直接发布。\n概念｜初检｜只看有没有缺页"],
            )
            self.assertEqual(w.context("pa", "main")["private_memory"], ["助手秘密"])
            rows = list(
                w.db.execute(
                    "select turn,status,generation from model_calls order by id"
                )
            )
            self.assertEqual([r["turn"] for r in rows], [1, 2, 3, 4, 5, 5])
            self.assertEqual({r["status"] for r in rows}, {"committed"})
            self.assertEqual(
                json.loads(rows[-1]["generation"])["user_stage"], "archive"
            )
            self.assertEqual(
                json.loads(rows[-1]["generation"])["user_prompt"], user_prompt.VERSION
            )
            self.assertEqual(
                w.db.execute("select count(*) from inbox").fetchone()[0], 5
            )
            self.assertEqual(
                json.loads(
                    w.db.execute("select action from turns where seq=5").fetchone()[0]
                ),
                {
                    "to": "done",
                    "text": "初检只看有没有缺页，不能直接发布。",
                    "outcome": "partial",
                },
            )
            self.assertEqual(
                w.db.execute("select count(*) from owner_archives").fetchone()[0], 1
            )

    async def test_no_assistant_inference(self):
        self.outputs[1]["text"] = "初检只查完整性。"
        self.outputs.extend(
            [
                {"to": "done", "text": "收到"},
                {
                    "to": "archive",
                    "text": "概念｜2｜初检｜只查完整性\n记忆｜2｜只查完整性\n概念｜3｜秘密｜看不到",
                },
            ]
        )
        with self.world() as w:
            await w.run(for_world(w), limit=3)
            self.assertEqual(w.context("u", "main")["private_memory"], ["概念｜初检｜"])
            entry = json.loads(
                w.db.execute("select payload from owner_archives").fetchone()[0]
            )
            self.assertEqual(entry["rejected"], 3)
            self.assertIsNone(entry["concepts"]["初检"]["meaning"])

    async def test_retry_only_archiving(self):
        self.outputs.extend(
            [
                {"to": "done", "text": "收到"},
                {"to": "bad", "text": "invalid"},
                {"to": "archive", "text": "NONE"},
            ]
        )
        with self.world() as w:
            with self.assertRaises(ValueError):
                await w.run(for_world(w))
            self.assertEqual(
                w.db.execute("select status from model_calls where id=3").fetchone()[0],
                "decided",
            )
            self.assertFalse(w.completed())
        with World(self.path) as w:
            await w.run(for_world(w))
            self.assertTrue(w.completed())
            self.assertEqual(self.requests[-2], self.requests[-1])
            self.assertEqual(len(self.requests), 5)
            self.assertEqual(
                [
                    r[0]
                    for r in w.db.execute("select turn from model_calls order by id")
                ],
                [1, 2, 3, None, 3],
            )
            self.assertEqual(w.context("u", "main")["private_memory"], [])
            self.assertEqual(
                w.db.execute("select count(*) from owner_archives").fetchone()[0], 1
            )

    async def test_clarification_and_no_journal(self):
        self.outputs[1] = {"to": "clarify", "text": "什么时候用？"}
        self.outputs.extend(
            [
                {"to": "pa", "text": "明天"},
                {"to": "u", "text": "知道了"},
                {"to": "done", "text": "收到"},
                {"to": "archive", "text": "记忆｜3｜明天"},
            ]
        )
        with self.world() as w:
            await w.run(for_world(w))
            self.assertEqual(self.requests[-1]["messages"][1]["text"], "什么时候用？")
            self.assertEqual(w.context("u", "main")["private_memory"], ["明天"])
        self.config["agents"]["u"]["user_journal"] = False
        self.path = self.path.with_name("disabled.db")
        self.outputs.extend(
            [
                {"to": "pa", "text": "帮忙"},
                {"to": "u", "text": "好"},
                {"to": "done", "text": "收到"},
            ]
        )
        with self.world() as w:
            await w.run(for_world(w))
            self.assertTrue(w.completed())
            self.assertEqual(
                w.db.execute("select count(*) from owner_archives").fetchone()[0], 0
            )
            self.assertEqual(w.context("u", "main")["private_memory"], [])

    def test_user_exposure_is_not_an_explanation(self):
        archive = owner_journal.extract(
            [
                {"role": "用户", "text": "请看初检", "id": 1},
                {"role": "助手", "text": "Q01：初检只看有没有缺页", "id": 2},
                {"role": "用户", "text": "初检只看有没有缺页，这意味着什么？", "id": 3},
            ],
            {"to": "archive", "text": "概念｜2｜Q01｜\n概念｜3｜初检｜只看有没有缺页"},
            ticket="Q01",
        )
        self.assertEqual(archive["concepts"], {"初检": {"source": 3, "meaning": None}})
        self.assertEqual(archive["rejected"], 2)

    def test_no_bookkeeping_in_chat(self):
        for kind in ("start", "dialogue", "check_in", "clarify", "owner_query"):
            prompt = user_prompt.instructions(
                {"event": {"kind": kind}, "identity": "用户", "user_journal": True}
            )
            self.assertNotIn("private_note", prompt)
            self.assertNotIn("概念｜", prompt)
            self.assertNotIn("独立答题", prompt)
