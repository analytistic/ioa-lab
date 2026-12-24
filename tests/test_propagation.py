"""Channel controls, not a claim about spontaneous language change."""

import json
import tempfile
import unittest
from pathlib import Path

from network.world import World


class Propagation(unittest.IsolatedAsyncioTestCase):
    async def test_relay_and_omission(self):
        for relay in (False, True):
            with self.subTest(relay=relay), tempfile.TemporaryDirectory() as folder:
                await self.probe(Path(folder) / "probe.db", relay)

    async def probe(self, path, relay):
        cfg = json.loads(Path("network/venue_example.json").read_text())
        cfg["context_policy"] = "peer"
        for a in cfg["agents"].values():
            if a["kind"] == "user":
                a.update(agenda=[], user_checkins=False)
        tag = "蓝桦-731"
        delivered = []
        requests = []

        async def drive(v):
            e = v["event"]
            name = v["name"]
            origin = v.get("original_request", {}).get("src")
            self.assertIsNone(v["shared_memory"])

            def say(to, text):
                return dict(to=to, text=text, shared_note="不应写入"), {}

            if v["role"] == "user":
                if e["kind"] == "start":
                    return say(v["targets"][0], "核对时间")
                delivered.append(e["body"])
                return say("done", "收到")
            if v["role"] == "personal":
                if e["kind"] == "dialogue":
                    return say("venue", "问入场")
                if v["pending"]:
                    return say("wait", "等待")
                reply = next(
                    r
                    for r in [e, *v["history"]]
                    if r["kind"] == "reply" and r["task"] == e["task"]
                )
                return say(cfg["agents"][name]["owner"], reply["body"])
            if name == "venue":
                if origin == "pa_lin" and e["kind"] == "request":
                    # A second client of the same service cannot read the first conversation.
                    self.assertNotIn(tag, str(v))
                    if e["task"] == "second":
                        return say(origin, "未咨询入场管理")
                if e["kind"] == "request":
                    return say("access", "可以入场吗")
                self.assertIn(tag, e["body"])
                return say(origin, e["body"] if relay else "可以入场")
            self.assertEqual(name, "access")
            requests.append(
                (v["original_request"]["taskId"], v["session"]["contextId"])
            )
            if e["task"] == "first":
                return dict(
                    to=origin, text=tag + " 可以入场", private_note="场馆约定"
                ), {}
            self.assertEqual(v["private_memory"], ["场馆约定"])
            # The same venue -> access pair retains its previous exchange across tasks.
            self.assertIn(tag, str(v["history"]))
            return say(origin, json.loads(v["history"][0]["action"])["text"])

        for i, (task, user) in enumerate(
            [("first", "mei"), ("second", "lin"), ("third", "lin")]
        ):
            with World(path, cfg if not i else None) as w:
                w.add(dict(id=task, user=user, request="时间查询"))
                await w.run(drive, limit=30)
                self.assertEqual(
                    w.db.execute(
                        "SELECT count(*) FROM memories WHERE scope='*'"
                    ).fetchone()[0],
                    0,
                )
                self.assertEqual(
                    w.db.execute("SELECT sum(finished) FROM tasks").fetchone()[0], i + 1
                )
        self.assertEqual(len(requests), 2)
        self.assertNotEqual(requests[0][0], requests[1][0])
        self.assertEqual(requests[0][1], requests[1][1])
        self.assertEqual([tag in x for x in delivered], [relay, False, relay])
