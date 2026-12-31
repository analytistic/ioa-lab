import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from studies.longitudinal.accuracy import Accuracy, exact
from studies.longitudinal.publisher import fingerprint


class StudyAccuracyTests(unittest.TestCase):
    def test_strict_fields(self):
        expected = {"row": [1, 4], "decision": "保留"}
        self.assertTrue(
            exact('{"decision":"保留","row":[1,4],"comment":"ok"}', expected)
        )
        for record in (
            '{"row":[1,4]}',
            '{"decision":"保留","row":[true,4]}',
            "[]",
            "null",
            "bad",
            None,
        ):
            self.assertFalse(exact(record, expected))

    def test_same_ticket_is_graded_per_assignment_and_period(self):
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        db.executescript("""
            CREATE TABLE observations (id INTEGER PRIMARY KEY,task,kind,actor);
            CREATE TABLE tasks(id TEXT PRIMARY KEY,owner);
            CREATE TABLE study_dispatch(task TEXT PRIMARY KEY,ticket);
            CREATE TABLE study_work(task TEXT PRIMARY KEY,record);
            INSERT INTO tasks VALUES('a','u1'),('b','u2'),('c','u1'),('d','u3');
            INSERT INTO study_dispatch VALUES('a','B201T01'),('b','B201T01'),('c','B201T02'),('d','B201T01');
        """)
        keys = {"B201T01": (1, {"x": 25}), "B201T02": (2, {"x": 35})}
        meter = Accuracy(keys)
        empty = meter.read(db)
        self.assertEqual(empty["scored"], 0)
        db.executescript("""
            INSERT INTO study_work VALUES ('a','{"x":25}'),('b','bad');
            INSERT INTO observations(task,kind,actor) VALUES ('a','done','u1'),('c','done','pa_u1');
        """)
        filed = meter.read(db)
        self.assertEqual(
            filed["periods"][0], {"step": 1, "correct": 1, "scored": 2, "unfiled": 0}
        )
        self.assertEqual(filed["scored"], 2)
        db.execute("INSERT INTO observations(task,kind,actor) VALUES('c','done','u1')")
        final = meter.read(db)
        self.assertEqual(
            final["periods"][1], {"step": 2, "correct": 0, "scored": 1, "unfiled": 1}
        )
        self.assertEqual((final["scored"], final["correct"]), (3, 1))
        self.assertEqual(final, meter.read(db))
        self.assertEqual(final, Accuracy(keys).read(db))
        self.assertEqual(filed["periods"][1]["scored"], 0)
        self.assertNotIn("B201", json.dumps(final))

    def test_only_matching_frozen_bank_can_score(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "evaluation.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE keys(ticket,record)")
            db.execute(
                "INSERT INTO keys VALUES('B201T01',?)",
                (json.dumps({"step": 1, "work": {"ok": 1}}),),
            )
        info = {
            "execution": "active",
            "graph": "g",
            "evaluation": fingerprint(path),
            "unique_tasks": 1,
            "tasks": 5,
        }
        (folder / "freeze.json").write_text(json.dumps(info))
        cal = {"bank": "active", "graph": "g"}
        self.assertIsNotNone(Accuracy.load(cal, [folder]))
        self.assertIsNone(Accuracy.load(dict(cal, bank="stale"), [folder]))
        path.write_bytes(b"changed")
        self.assertIsNone(Accuracy.load(cal, [folder]))
