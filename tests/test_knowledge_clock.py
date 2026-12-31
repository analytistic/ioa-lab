import sqlite3
import unittest
from contextlib import closing

from network.knowledge_clock import current, publish


class KnowledgeClockTest(unittest.TestCase):
    def test_old_experiment_is_read_only(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertIsNone(current(db))
            self.assertEqual(
                db.execute("select count(*) from sqlite_master").fetchone()[0], 0
            )

    def test_clock_belongs_to_one_experiment_and_moves_only_on_commit(self):
        digest = "a" * 64
        with (
            closing(sqlite3.connect(":memory:")) as db,
            closing(sqlite3.connect(":memory:")) as other,
        ):
            with db:
                publish(db, digest, 1)
                publish(db, digest, 6)
            self.assertIsNone(current(other))
            self.assertEqual(current(db), {"digest": digest, "day": 6})
            publish(db, digest, 9)
            db.rollback()
            for invalid in [(digest, 5), ("b" * 64, 8), ("preview", 7), (digest, 1.2)]:
                with self.assertRaises(ValueError):
                    publish(db, *invalid)
            self.assertEqual(current(db), {"digest": digest, "day": 6})
