import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path


class ServiceTest(unittest.TestCase):
    def test_live_queue_and_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "live.db"
            copy = Path(folder) / "copy.db"

            def cmd(name, *args):
                return [sys.executable, "-m", "network", name, str(db), *args]

            def run(name, *args):
                return subprocess.check_output(cmd(name, *args), timeout=6, text=True)

            def until_done(n):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if db.exists():
                        with closing(sqlite3.connect(db)) as conn:
                            if (
                                conn.execute(
                                    "select 1 from sqlite_master where name='tasks'"
                                ).fetchone()
                                and conn.execute(
                                    "select count(*) from tasks where finished=1"
                                ).fetchone()[0]
                                >= n
                            ):
                                return
                    time.sleep(0.03)
                self.fail("queue did not advance")

            proc = subprocess.Popen(
                cmd("start", "--backend", "fixture", "--continuous"),
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                until_done(2)
                run("add", "mei", "检查额外安排")
                until_done(3)
                run("snapshot", str(copy))
                proc.send_signal(signal.SIGINT)
                out, _ = proc.communicate(timeout=5)
                self.assertEqual(proc.returncode, 0, out)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
            with closing(sqlite3.connect(copy)) as conn:
                self.assertEqual(
                    conn.execute("select sum(finished) from tasks").fetchone()[0], 3
                )
            run("add", "lin", "检查后续安排")
            run("resume", "--limit", "1")
            self.assertIn("未处理 1", run("status"))
            run("resume", "--limit", "2")
            self.assertTrue(run("log", "--actor", "venue").strip())
