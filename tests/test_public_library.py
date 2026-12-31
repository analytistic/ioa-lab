"""The local library uses only the acting node and the runner's date."""

import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from network import tools, workspace
from network.world import World
from studies.longitudinal import distribution, library, prepare_library, publisher
from tests.test_distribution import small_bank


class LibraryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(workspace, "INPUT_ROOT", root / "inputs"))
        self.enterContext(patch.object(publisher, "BANKS", root / "installed"))
        small_bank(root)
        self.cfg, _, _ = distribution.bind(root, day_seconds=1)
        self.before = self.cfg["personal_contacts"]["pa_u000"].copy()
        prepare_library.configure(self.cfg)
        self.path = root / "scenario.db"
        self.clock = self.enterContext(patch.object(publisher, "time"))
        self.clock.monotonic_ns.return_value = 0
        index = root / "index.sqlite"
        with closing(sqlite3.connect(index)) as db, db:
            db.executescript("""
                CREATE TABLE grants(agent,shelf,streams);
                CREATE TABLE graph(digest);
                CREATE TABLE documents(shelf,doc,title,day);
                CREATE TABLE passages(shelf,doc,n,day,body,zh,en);
                CREATE VIRTUAL TABLE lookup USING fts5(terms,body,content='');
                CREATE TABLE observations(series,n,day,body);
                INSERT INTO documents VALUES ('payments_e','fees','Fee rules',35);
                INSERT INTO passages VALUES ('payments_e','fees',1,35,'Charge verified payments.','支付核对','verified payments');
                INSERT INTO lookup(rowid,terms,body) VALUES (1,'支付 付核 核对 verified payments','charge verified payments');
                INSERT INTO passages VALUES ('payments_e','fees',2,46,'A new cap.','新上限','new cap');
                INSERT INTO lookup(rowid,terms,body) VALUES (2,'新上 上限 new cap','new cap');
                INSERT INTO observations VALUES ('pay',1,35,'[35,"E","A","B","C",18,0,1,0]');
                INSERT INTO observations VALUES ('pay',2,46,'[46,"E","A","B","C",29,0,1,0]');
            """)
            db.execute("INSERT INTO graph VALUES(?)", ("b" * 64,))
            for n, a in self.cfg["agents"].items():
                if a["kind"] == "public":
                    shelf, role = n.rsplit("_", 1)
                    db.execute(
                        "INSERT INTO grants VALUES(?,?,?)",
                        (
                            n,
                            shelf,
                            '["pay"]'
                            if shelf == "payments_e" and role != "editor"
                            else "[]",
                        ),
                    )
        self.digest = distribution.install_bank(index)
        self.cfg["study"]["calendar"]["library"] = self.digest

    def test_roles(self):
        agents = self.cfg["agents"]
        public = [n for n, a in agents.items() if a["kind"] == "public"]
        self.assertEqual(len(public), 60)
        self.assertEqual(len([n for n in public if "projects" in agents[n]]), 20)
        self.assertEqual(
            set(map(prepare_library.renamed, self.before)),
            set(self.cfg["personal_contacts"]["pa_u000"]),
        )
        self.assertTrue(
            all(n in agents for n in self.cfg["personal_contacts"]["pa_u000"])
        )
        with ExitStack() as stack, self.assertRaises(ValueError):
            library.Library(stack, self.digest, "c" * 64)

    def test_editors_know_their_own_institutions_and_same_domain_peers(self):
        with World(self.path, self.cfg, backend="model") as w:
            editors = {n for n, node in w.agents.items() if "projects" in node}
            self.assertEqual(set(self.cfg["individual_contacts"]), editors)
            for topics in (
                {"payments", "ledger", "retail", "procurement"},
                {"software", "evidence", "hri"},
                {"markets", "venture", "risk"},
            ):
                group = {n for n in editors if n.split("_")[0] in topics}
                for editor in group:
                    shelf = editor.removesuffix("_editor")
                    expected = (group - {editor}) | {shelf + "_office", shelf + "_lab"}
                    self.assertEqual(set(w.contacts(editor)), expected)
                    self.assertNotIn(shelf + "_office", w.initial_contacts)
            with w.db:
                w.release(False, experiment=True)
            views = [w.view(m) for m in w.heads() if m["kind"] == "initiative"]
            self.assertEqual(len(views), 20)
            for view in views:
                self.assertEqual(
                    set(view["contacts"]), w.initial_contacts[view["name"]]
                )
                self.assertEqual(set(view["targets"]), set(view["contacts"]) | {"done"})
                self.assertFalse(
                    set(view.get("fixedContacts", [])) & set(w.pa.values())
                )

    async def test_scope_time_and_case_coexist(self):
        with World(self.path, self.cfg, backend="model") as w:
            with w.db:
                w.release(False, experiment=True)

            async def query(name, q):
                view = {"name": name, "role": "public", "event": {"kind": "request"}}
                node = w.agents[name]
                offered = tools.available(node, view, w, None)
                return (
                    await tools.execute(
                        {"to": "kb_search", "text": q}, offered, node, view, w, None
                    )
                )["results"]

            p = "payments_e_lab"
            self.assertEqual((await query(p, "支付核对"))[0]["document"], "fees")
            self.assertTrue(await query(p, "B001T01"))
            self.assertFalse(await query(p, "B001T02"))
            self.assertEqual((await query(p, "pay:1"))[0]["values"]["eur_cents"], 18)
            for key in ("cap", "fees:2", "pay:2"):
                self.assertFalse(await query(p, key))
            for key in ("verified payments", "fees:1", "pay:1", "B001T01", "catalog"):
                self.assertFalse(await query("retail_e_office", key))
            self.assertTrue(await query("payments_e_editor", "fees:1"))
            self.assertFalse(await query("payments_e_editor", "pay:1"))
            self.assertFalse(await query(p, " @other"))
            with w.db:
                self.clock.monotonic_ns.return_value = 11_000_000_000
                w.release(False, experiment=True)
            self.assertEqual((await query(p, "cap"))[0]["published"], 46)
            self.assertTrue(await query(p, "pay:2"))
            self.assertTrue(await query(p, "B001T02"))
            self.assertEqual((await query(p, "pay"))[0]["line"], 2)
        with World(self.path) as resumed:
            self.assertEqual(
                resumed.publisher.lookup(p, "fees:2")["results"][0]["published"], 46
            )

    async def test_requested_files_are_not_local_inputs(self):
        from studies.longitudinal import batch_export

        with closing(sqlite3.connect(self.path.parent / "tasks.sqlite")) as src, src:
            # Deliberately disagree with the archive. Only identifiers select data.
            src.execute(
                "UPDATE packets SET trial=?",
                (
                    "check,version,source,row_ref,published,x,y,z\n1,B,pay,1,35,999,1,0\n",
                ),
            )
        calendar = self.cfg["study"]["calendar"]
        calendar["bank"] = distribution.install_bank(self.path.parent / "tasks.sqlite")
        ticket = "B001T01"
        calendar["remote_payments"] = [ticket, "B001T02"]
        with World(self.path, self.cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            with w.db:
                w.release(False, experiment=True)
            (event,) = w.heads()
            self.assertEqual(w.publisher.case(event["task"])["inputs"], {})
            self.assertFalse(
                workspace.INPUT_ROOT.exists() and list(workspace.INPUT_ROOT.iterdir())
            )
            self.assertFalse(batch_export.files(w.publisher, "retail_e_office", ticket))
            self.assertFalse(
                batch_export.files(w.publisher, "payments_e_lab", "B001T02")
            )
            csv_file, instructions = batch_export.files(
                w.publisher, "payments_e_lab", ticket
            )
            self.assertIn(b"1,B,pay,1,35,18,0,0,", csv_file.raw)
            self.assertEqual(instructions.raw, b"read B001T01")
            view = {
                "role": "public",
                "name": "payments_e_lab",
                "event": {"id": 9, "kind": "request"},
                "original_request": {"body": "B001T011"},
            }
            self.assertIn("error", await batch_export.export(w, view, ticket))
            with patch("network.attachments.store") as save:
                view["original_request"]["body"] = "Please export B001T01."
                answer = await batch_export.export(w, view, ticket)
                save.assert_awaited_once()
                self.assertIn(
                    "/workspace/exports/message-9/B001T01/trial.csv", answer["paths"]
                )
                self.assertEqual(
                    w.db.execute("SELECT count(*) FROM file_transfers").fetchone()[0], 0
                )

    def network_scenario(self):
        from studies.longitudinal.prepare_run import retime

        path = self.path.parent / "tasks.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "UPDATE packets SET trial=?",
                (
                    (
                        "check,version,source,row_ref,published,x,y,z\n"
                        "1,B,pay,1,35,18,0,0\n2,C,doc,fees#1,35,4,9,2\n3,D,pay,1,35,18,0,0\n"
                    ),
                ),
            )
        cal = self.cfg["study"]["calendar"]
        cal["bank"] = distribution.install_bank(path)
        cal["network_inputs"] = True
        self.cfg["study"]["rpm"] = 150
        retime(self.cfg, 120)
        return self.cfg

    def test_monitor_shows_first_day_without_releasing_anything(self):
        from network import knowledge_clock
        from network.api import Controller

        controller = Controller(self.path.parent / "monitor", self.network_scenario())
        try:
            self.assertIsNone(controller.state(-1)["study_metrics"])
            controller.select(None)
            w = controller.w
            status = controller.state(-1)
            self.assertEqual(status["knowledge_graph"]["day"], 35)
            self.assertTrue(status["knowledge_graph"]["initial"])
            self.assertEqual(status["study_metrics"]["assigned"], 0)
            self.assertIsNone(knowledge_clock.current(w.db))
            self.assertEqual(
                w.db.execute("SELECT count(*) FROM inbox").fetchone()[0], 0
            )
            with w.db:
                w.release(False, experiment=True)
            status = controller.state(-1)
            self.assertFalse(status["knowledge_graph"]["initial"])
            self.assertEqual(status["study_metrics"]["assigned"], 1)
        finally:
            for w in controller.worlds.values():
                w.close()

    async def test_remote_batch_row_identity_and_local_miss(self):
        import csv
        import io

        from network.drivers import prompt
        from network.rate import ModelRate
        from studies.longitudinal import batch_export

        cfg = self.network_scenario()
        with World(self.path, cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            with w.db:
                w.release(False, experiment=True)
            self.assertEqual(w.publisher.day_ms, 120000)
            self.assertEqual(w.publisher.monitor.read(w.publisher)["assigned"], 1)
            self.assertEqual(w.publisher.cases["u000-000002"]["due_ms"], 1320000)
            self.assertEqual(w.publisher.case("u000-000001")["inputs"], {})
            self.assertFalse(workspace.INPUT_ROOT.exists())
            for actor in ("payments_e_lab", "payments_e_office"):
                self.assertFalse(batch_export.files(w.publisher, actor, "B001T02"))
                f, _ = batch_export.files(w.publisher, actor, "B001T01")
                rows = list(csv.DictReader(io.StringIO(f.raw.decode())))
                self.assertEqual([r["batch_row"] for r in rows], ["1", "2", "3"])
                self.assertEqual([r["row_ref"] for r in rows], ["1", "fees#1", "1"])
            for actor in ("payments_e_editor", "ledger_e_lab"):
                self.assertFalse(batch_export.files(w.publisher, actor, "B001T01"))
            rate = ModelRate.for_world(w)
            self.assertEqual(rate.limit, 150)
            rate.set_limit(90)
            with w.db:
                (m,) = w.heads()
                await w.commit(
                    m, w.view(m), ({"to": "pa_u000", "text": "check B001T01"}, {})
                )
                (m,) = w.heads()
                node = w.contacts("pa_u000")[0]
                await w.commit(
                    m, w.view(m), ({"to": node, "text": "check B001T01"}, {})
                )
                m = next(x for x in w.heads() if x["dst"] == node)
                v = w.view(m)
                self.assertIn(
                    "suggest asking other institutions", prompt(v)[0]["content"]
                )
        with World(self.path) as w:
            self.assertEqual(ModelRate.for_world(w).limit, 90)
            stats = w.publisher.monitor.read(w.publisher)
            self.assertEqual(stats["requests"], 1)
            self.assertEqual(stats["dialogue"], 1)
            self.assertEqual(stats["relays"], 0)
            self.assertEqual(stats, w.publisher.monitor.read(w.publisher))

    async def test_independent_owner_evidence(self):
        import json

        from network.drivers import prompt
        from studies.longitudinal.replay import snapshots

        cfg = self.network_scenario()
        with World(self.path, cfg, backend="model") as w:
            w.paused.update(set(w.plans) - set(w.pa))
            with w.db:
                w.release(False, experiment=True)
                for dst, text in (
                    ("pa_u000", "请复核"),
                    ("report_blocker", "还缺数据"),
                    ("pa_u000", "再找找"),
                    ("file_work", "PRIVATE"),
                    ("u000", "可交付"),
                    ("pa_u000", "依据呢"),
                    ("u000", "已复核六份"),
                    ("done", "收到"),
                ):
                    (m,) = w.heads()
                    v = w.view(m)
                    action = {"to": dst, "text": text}
                    if v["role"] == "user":
                        w.db.execute(
                            """INSERT INTO model_calls(msg,actor,task,attempt,step,prompt,status)
                                VALUES(?,?,?,1,0,?,'returned')""",
                            (m["id"], m["dst"], m["task"], json.dumps(prompt(v))),
                        )
                    if dst == "done":
                        action["_archive"] = {
                            "memory": [{"text": "最终记录"}],
                            "concepts": {},
                        }
                    w.tick += 1
                    await w.commit(m, v, (action, {}))
                    partial = w.publisher.monitor.read(w.publisher)
                    if dst in ("report_blocker", "file_work"):
                        self.assertEqual(partial["delivered"], 0)
                        self.assertEqual(partial["followups"], 0)
                self.assertEqual(partial["delivered"], 1)
                self.assertEqual(partial["continued"], 1)
                self.assertEqual(partial["followups"], 1)
                self.assertEqual(partial["dialogue"], 6)
        with World(self.path) as w:
            self.assertEqual(partial, w.publisher.monitor.read(w.publisher))
            rows = list(snapshots(w.db, "u000-000001"))
            self.assertEqual(
                [r["stage"] for r in rows], ["start", "blocker", "delivery", "followup"]
            )
            self.assertNotIn("依据呢", str(rows[2]["before_reply"]))
            self.assertEqual(rows[2]["after_reply"][-1]["text"], "依据呢")
            self.assertNotIn("最终记录", str(rows[:-1]))
            self.assertNotIn("已复核六份", str(rows[:-1]))
            self.assertNotIn("PRIVATE", str(rows))
            self.assertIn("最终记录", str(rows[-1]["archive"]))
