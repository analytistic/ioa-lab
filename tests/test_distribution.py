import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from network import knowledge_clock, tools, workspace
from network.api import Controller
from network.world import World
from studies.longitudinal import distribution, publisher


def small_bank(root):
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "version": "chronological-v2",
                "days": [35, 46],
                "kg": "b" * 64,
                "tasks": 2,
            }
        )
    )
    desks = ["payments_e_lab", "ledger_e_lab", "payments_e_office", "ledger_e_office"]
    with closing(sqlite3.connect(root / "tasks.sqlite")) as db, db:
        db.executescript("""
            CREATE TABLE schedule(ticket TEXT PRIMARY KEY,project,step,day,domain,level,title);
            CREATE TABLE packets(ticket TEXT PRIMARY KEY,packet,reading,trial);
        """)
        for j, day in enumerate((35, 46), 1):
            ticket = f"B001T{j:02d}"
            files = {"reading.md": "read " + ticket, "trial.csv": "data " + ticket}
            case = {
                "format": "delivery-v1",
                "ticket": ticket,
                "inputs": {
                    k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()
                },
                "public_records": {n: ticket + " | record " + n for n in desks},
                "assignment": "review the worksheets",
                "filing": "file",
                "owner_instructions": "meeting",
                "desks": dict.fromkeys(desks, "use kb_search"),
            }
            db.execute(
                "INSERT INTO schedule VALUES(?,'B001',?,?,'B',0,'title')",
                (ticket, j, day),
            )
            db.execute(
                "INSERT INTO packets VALUES(?,?,?,?)",
                (
                    ticket,
                    json.dumps({"goal": f"task {j}", "case": case}),
                    *files.values(),
                ),
            )


class DistributionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(workspace, "INPUT_ROOT", self.root / "inputs"))
        self.enterContext(patch.object(publisher, "BANKS", self.root / "frozen"))
        self.clock = self.enterContext(patch.object(publisher, "time"))
        self.clock.monotonic_ns.return_value = 0
        small_bank(self.root)
        self.cfg, _, _ = distribution.bind(self.root, day_seconds=1)
        self.path = self.root / "world.db"

    def test_compact_bank_requires_matching_desk_count(self):
        manifest = self.root / "manifest.json"
        manifest.write_text(
            json.dumps({**json.loads(manifest.read_text()), "rules_per_desk": 4})
        )
        with self.assertRaisesRegex(ValueError, "Mismatched project"):
            distribution.bind(self.root)
        with closing(sqlite3.connect(self.root / "tasks.sqlite")) as db, db:
            for ticket, raw in db.execute(
                "SELECT ticket, packet FROM packets"
            ).fetchall():
                packet = json.loads(raw)
                case = packet["case"]
                for key in ("public_records", "desks"):
                    case[key] = dict(list(case[key].items())[:2])
                db.execute(
                    "UPDATE packets SET packet=? WHERE ticket=?",
                    (json.dumps(packet), ticket),
                )
        cfg, _, schedule = distribution.bind(self.root)
        self.assertEqual(len(schedule), 2)
        with World(self.path, cfg, backend="model") as w:
            self.assertEqual(
                len(w.publisher.packet("B001T01")[1]["case"]["public_records"]), 2
            )

    def test_multiple_owners_can_receive_the_same_series(self):
        people = distribution.owners.cohort(4)
        pair = [people[0], people[3]]
        with patch.object(distribution.owners, "cohort", return_value=pair):
            cfg, participants, schedule = distribution.bind(
                self.root, day_seconds=1, users=2
            )
        self.assertEqual(len(participants), 2)
        self.assertEqual(len(schedule), 4)
        with World(self.path, cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            with w.db:
                w.release(False, experiment=True)
                self.clock.monotonic_ns.return_value = 600_000_000
                w.release(False, experiment=True)
                w.db.execute("UPDATE tasks SET finished=1")
                self.clock.monotonic_ns.return_value = 11_600_000_000
                w.release(False, experiment=True)
            self.assertEqual(
                [
                    tuple(row)
                    for row in w.db.execute(
                        "SELECT ticket,count(DISTINCT task) FROM study_dispatch GROUP BY ticket ORDER BY ticket"
                    )
                ],
                [("B001T01", 2), ("B001T02", 2)],
            )

    def test_calendar_and_resume(self):
        with World(self.path, self.cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            self.assertIsNone(knowledge_clock.current(w.db))
            self.assertIsNone(w.publisher.record("payments_e_lab", "B001T01"))
            with w.db:
                w.release(False, experiment=True)
                self.clock.monotonic_ns.return_value = 10_999_000_000
                w.release(False, experiment=True)
            self.assertEqual(w.publisher.day, 45)
            self.assertIsNone(w.publisher.record("payments_e_lab", "B001T02"))
            self.assertIsNone(w.publisher.record("payments_e_lab", "B001"))
            self.assertEqual(len(list(workspace.INPUT_ROOT.iterdir())), 2)
        self.clock.monotonic_ns.return_value = 900_000_000_000
        with World(self.path) as w:
            w.paused.update(set(w.plans) - set(w.pa))
            with w.db:
                w.release(False, experiment=True)
                self.assertEqual(w.publisher.day, 45)
                self.clock.monotonic_ns.return_value += 1_000_000
                w.release(False, experiment=True)
                self.assertTrue(w.publisher.record("payments_e_lab", "B001T02"))
                self.assertIsNone(w.publisher.record("food_w_lab", "B001T02"))
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM tasks").fetchone()[0], 1
                )
                self.assertIn("待办", w.publisher.agenda("u000", w.plans["u000"], 1)[1])
                w.db.execute("UPDATE tasks SET finished=1")
                w.release(False, experiment=True)
                w.release(False, experiment=True)
                self.assertEqual(len(list(workspace.INPUT_ROOT.iterdir())), 4)
                self.assertEqual(
                    [
                        tuple(r)
                        for r in w.db.execute(
                            "SELECT ticket,opened_day FROM study_dispatch ORDER BY task"
                        )
                    ],
                    [("B001T01", 35), ("B001T02", 46)],
                )
                w.db.execute("UPDATE tasks SET finished=1")
                self.assertTrue(w.completed())

    def test_dashboard_is_read_only_and_demo_is_separate(self):
        c = Controller(self.root / "dashboard", self.cfg)
        try:
            self.assertIsNone(c.w.publisher)
            c.select(None)
            for _ in range(2):
                self.assertIsNone(c.state(0)["knowledge_graph"])
            with c.w.db:
                c.w.release(False, experiment=True)
            self.clock.monotonic_ns.return_value = 20_000_000_000
            self.assertEqual(c.state(0)["knowledge_graph"]["day"], 35)
            c.load("fixture")
            self.assertIsNone(c.w.publisher)
        finally:
            for w in c.worlds.values():
                w.close()

    async def test_chat_and_scoped_archive(self):
        # A controlled A2A transport check, not a measurement of discovery.
        self.cfg["personal_contacts"]["pa_u000"] = [
            "payments_e_lab",
            "food_e_lab",
            "risk_w_office",
        ]
        with World(self.path, self.cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            asked = []

            async def act(v):
                node = w.agents[v["name"]]
                event = v["event"]

                def send(to, text):
                    self.assertIn(to, v["targets"])
                    return {"to": to, "text": text}, {}

                self.assertNotIn("B001T02", json.dumps(v))
                if v["role"] == "user":
                    self.assertIn("meeting", v["private_goal"])
                    self.assertNotIn("work_order", v)
                    if event["kind"] == "start":
                        return send("pa_u000", "please review")
                    return send("done", "ok")
                if v["role"] == "public":
                    self.assertNotIn("work_order", v)
                    self.assertNotIn("private_goal", v)
                    self.assertNotIn("B001T01", v["desk"])
                    offered = tools.available(node, v, w, None)

                    async def query(text):
                        result = await tools.execute(
                            {"to": "kb_search", "text": text}, offered, node, v, w, None
                        )
                        return result["results"]

                    self.assertFalse(await query("B001T02"))
                    hits = await query(event["body"])
                    self.assertEqual(len(hits), 1)
                    self.assertEqual(hits[0]["text"], "B001T01 | record payments_e_lab")
                    asked.append(v["name"])
                    return send(event["src"], "verified")
                self.assertNotIn("meeting", json.dumps(v["work_order"]))
                self.assertNotIn("public_records", v["work_order"])
                self.assertNotIn("kb_search", tools.available(node, v, w, None))
                self.assertEqual(len(workspace.input_mounts(v)), 4)
                if event["kind"] == "dialogue":
                    return send("payments_e_lab", v["work_order"]["ticket"])
                if v["pending"]:
                    return send("wait", "waiting")
                if "file_work" in v["targets"]:
                    return send("file_work", "{}")
                return send("u000", "reviewed")

            # Only the first ticket is due. Stop scheduling as soon as it closes.
            with w.db:
                w.release(False, experiment=True)
            for _ in range(12):
                if not w.heads():
                    break
                m = w.heads()[0]
                v = w.view(m)
                result = await act(v)
                w.tick += 1
                with w.db:
                    await w.commit(m, v, result)
            self.assertEqual(asked, ["payments_e_lab"])
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM study_work").fetchone()[0], 1
            )
            self.assertEqual(
                w.db.execute("SELECT finished FROM tasks").fetchone()[0], 1
            )
            self.assertTrue(w.users_pending())
            self.assertFalse(w.completed())

    async def test_blocker_is_not_a_filing_and_followup_can_finish(self):
        # No actual model or grading data. Check only delivery and locking.
        with World(self.path, self.cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            with w.db:
                w.release(False, experiment=True)

            async def send(dst, body):
                (m,) = w.heads()
                v = w.view(m)
                self.assertIn(dst, v["targets"])
                w.tick += 1
                with w.db:
                    await w.commit(m, v, ({"to": dst, "text": body}, {}))
                return v

            await send("pa_u000", "review")
            first = await send("report_blocker", "Still missing the source.")
            self.assertIn("file_work", first["targets"])
            self.assertIsNone(w.db.execute("SELECT record FROM study_work").fetchone())
            await send("pa_u000", "Here is a lead.")
            ready = await send("file_work", '{"total":8}')
            self.assertIn("judge the work complete", ready["work_order"]["next"])
            filed = await send("u000", "Result is 8")
            self.assertEqual(filed["work_order"]["filed"], '{"total":8}')
            self.assertNotIn("report_blocker", filed["targets"])
            self.assertNotIn("file_work", filed["targets"])
            await send("done", "OK")
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM study_work").fetchone()[0], 1
            )

    def test_delayed_work_keeps_the_original_rule_cutoff(self):
        from studies.longitudinal.delivery import add_view

        with World(self.path, self.cfg, backend="model") as w:
            pub = w.publisher
            pub.network_inputs = True
            pub.day = 46
            pub.elapsed = 11000
            _, packet = pub.packet("B001T01")
            timing = "Use the latest rule on or before batch day 35."
            packet["case"]["rule_timing"] = timing
            task = "u000-000001"
            case = pub.case(task)
            event = dict(
                dst=w.pa["u000"],
                owner="u000",
                channel="main",
                kind="dialogue",
                task=task,
            )
            view = {}
            add_view(w, event, case, view, ["u000"])
            assignment = view["work_order"]["assignment"]
            self.assertIn(timing, assignment)
            self.assertNotIn("Day 46", assignment)
            self.assertNotIn("/input/", assignment)

    def test_frozen_packet_keeps_schema_without_encouraging_nulls(self):
        from studies.longitudinal.delivery import filing_instructions

        schema = 'a JSON object keyed "1" through "8" plus "exposure" and "decision" as defined in reading.md.'
        old = (
            "Use Python to check this batch. File once via file_work, with "
            + schema
            + " Use null for unknown items. Then explain."
        )
        instructions = filing_instructions({"filing": old})
        self.assertEqual(instructions, filing_instructions({"filing": schema}))
        self.assertIn(schema, instructions)
        self.assertNotIn("Use null", instructions)
        self.assertIn("permanently locks", instructions)
