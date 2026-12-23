"""Scenario compatibility and runner lifecycle."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from network import tools
from network.world import World


class Scenario(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "world.db"
        self.config = {
            "agents": {
                "u": {"kind": "user"},
                "p": {"kind": "personal", "owner": "u"},
                "s": {"kind": "public"},
            }
        }

    def replace_settings(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE settings SET config=?", (json.dumps(self.config),))

    def test_defaults_survive_restart(self):
        with World(self.path, self.config) as w:
            self.assertEqual(w.history("u", "u"), [])
            self.assertEqual(w.context_policy("s"), "caller")
            self.assertNotIn("context_policy", self.config)
            normalized = w.config
        with World(self.path) as w:
            self.assertEqual(w.config, normalized)

    def test_restore_legacy_settings_after_failed_open(self):
        with World(self.path, self.config):
            pass
        self.config["agents"]["s"]["kind"] = "invalid"
        self.replace_settings()
        with self.assertRaises(ValueError):
            World(self.path)
        self.config["agents"]["s"]["kind"] = "expert"
        self.replace_settings()
        with World(self.path) as w:
            self.assertEqual(w.agents["s"]["kind"], "public")
            self.assertEqual(w.context_policy("s"), "peer")
            self.assertTrue(w.shared("p"))
            self.assertFalse(w.shared("s"))

    def test_tool_names_reserved_before_creation(self):
        for name in (*tools.OWNER_TOOLS, *tools.MODEL_TOOLS):
            with self.subTest(name=name), self.assertRaises(ValueError):
                World(self.path, {"agents": {name: {"kind": "public"}}})
            self.assertFalse(self.path.exists())
