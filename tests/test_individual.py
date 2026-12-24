import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from network import workspace
from network.demo import fixture_driver
from network.workspace import volume
from network.world import World


class Individual(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_network(self):
        config = json.loads(Path("network/venue_example.json").read_text())
        for n, agent in config["agents"].items():
            if agent["kind"] == "user":
                agent.update(agenda=[], user_checkins=False)
        visits = []
        driver = fixture_driver(config)

        async def record(v):
            if v["name"] == "mira":
                visits.append(v)
            return await driver(v)

        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "world.db"
            for i, user in enumerate(["mei", "lin", "mei"]):
                with World(db, None if i else config) as w:
                    self.assertEqual(w.agents["mira"]["max_parallel_ips"], 5)
                    self.assertTrue(w.shared("mira"))
                    self.assertFalse(w.shared("venue"))
                    w.add(dict(id=str(i), user=user, request="安排活动"))
                    await w.run(record, limit=75)
                    self.assertEqual(
                        w.db.execute("select count(*) from failures").fetchone()[0], 0
                    )
            a, b, c = visits
            self.assertFalse(a["shared_memory"])
            self.assertTrue(b["shared_memory"])
            self.assertFalse(b["private_memory"])
            self.assertFalse(b["history"])
            self.assertTrue(c["private_memory"])
            self.assertTrue(c["history"])
            self.assertEqual(a["event"]["contextId"], c["event"]["contextId"])
            self.assertNotEqual(a["event"]["contextId"], b["event"]["contextId"])
            self.assertEqual(volume("demo", a), volume("demo", c))
            self.assertEqual(volume("demo", a), volume("demo", b))
            self.assertNotEqual(volume("demo", a), volume("demo", dict(a, name="kai")))
            self.assertNotEqual(volume("demo", a), volume("another", a))

    @unittest.skipUnless(
        os.getenv("IOA_TEST_DOCKER") == "1", "Docker integration disabled"
    )
    async def test_two_contacts_share_live_volume(self):
        config = json.loads(Path("network/venue_example.json").read_text())
        for agent in config["agents"].values():
            if agent["kind"] == "user":
                agent.update(agenda=[], user_checkins=False)
        driver = fixture_driver(config)
        reports = []
        # Neither container can finish unless the other one is already running.
        script = """
from pathlib import Path
import fcntl, socket, time
here=socket.gethostname()
Path(me).write_text(here)
deadline=time.monotonic()+7
while not (Path(peer).exists() and Path(peer).read_text()):
    assert time.monotonic()<deadline
    time.sleep(0.05)
with open("counter","a+") as f:
    fcntl.flock(f,fcntl.LOCK_EX)
    f.seek(0)
    count=int(f.read() or 0)
    time.sleep(.1)
    f.seek(0)
    f.truncate()
    f.write(str(count+1))
    f.flush()
print(here,Path(peer).read_text(),count+1)
"""
        with (
            tempfile.TemporaryDirectory() as d,
            World(Path(d) / "test.db", config) as w,
        ):
            ns = str(w.path)

            async def record(v):
                if v["name"] == "mira":
                    me = v["event"]["src"]
                    peer = "pa_lin" if me == "pa_mei" else "pa_mei"
                    reports.append(
                        await asyncio.to_thread(
                            workspace.run,
                            ns,
                            v,
                            "python",
                            f"me={me!r}; peer={peer!r}\n" + script,
                        )
                    )
                return await driver(v)

            for user in ("mei", "lin"):
                w.add(dict(id=user, user=user, request="安排活动"))
            vol = volume(
                ns, dict(name="mira", role="public", service_mode="individual")
            )
            try:
                await w.run(record, limit=100)
                self.assertEqual(len(reports), 2)
                for r in reports:
                    self.assertEqual(r["volume"], vol)
                    self.assertEqual(r["exit_code"], 0, r)
                a, b = [r["output"].split() for r in reports]
                self.assertNotEqual(a[0], b[0])
                self.assertEqual(a[:2], b[:2][::-1])
                self.assertEqual({a[2], b[2]}, {"1", "2"})
            finally:
                subprocess.run(["docker", "volume", "rm", vol], capture_output=True)
