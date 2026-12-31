import asyncio
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from a2a.types import Part

from harness import parse
from network import attachments, workspace
from network.experiments import remove_workspaces
from network.world import World


class Files(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(
            parse('{"to":"b","text":"see","attachments":["sample.csv"]}')[
                "attachments"
            ],
            ["sample.csv"],
        )
        with self.assertRaises(ValueError):
            parse('{"to":"b","text":"see","attachments":"sample.csv"}')

    def test_boundary(self):
        self.assertEqual(attachments.relative("/workspace/dir/a.txt"), "dir/a.txt")
        for name in (
            "/host/file",
            "/workspace/../x",
            "a//b",
            ".",
            "a/./b",
            "\\foo",
            "a\nb",
            "",
        ):
            with (
                self.subTest(name=name),
                self.assertRaises(attachments.AttachmentError),
            ):
                attachments.relative(name)
        a = Part(filename="a", raw=b"x")
        for parts in (
            [a, Part(filename="A", raw=b"")],
            [Part(filename="/workspace/x", raw=b"")],
            [Part(filename="bad", text="data")],
            [a] * 9,
        ):
            with self.assertRaises(attachments.AttachmentError):
                attachments.validate(parts)
        with (
            patch.object(attachments, "LIMIT", 1),
            self.assertRaises(attachments.AttachmentError),
        ):
            attachments.validate([a, Part(filename="b", raw=b"x")])


@unittest.skipUnless(os.getenv("IOA_TEST_DOCKER") == "1", "needs ioa-workspace:local")
class FileDelivery(unittest.IsolatedAsyncioTestCase):
    @patch.dict(os.environ, {"IOA_DOCKER": "1"})
    async def test_relay(self):
        agents = {
            "u": {
                "kind": "user",
                "identity": "client",
                "user_checkins": False,
                "agenda": ["request"],
            },
            "v": {"kind": "user", "identity": "other client", "agenda": []},
            "p": {"kind": "personal", "owner": "u", "identity": "pa"},
            "q": {"kind": "personal", "owner": "v", "identity": "other pa"},
            "a": {"kind": "public", "identity": "institution"},
            "b": {"kind": "public", "identity": "writer", "service_mode": "individual"},
        }
        data = b"\xff\x00\x80"
        digest = hashlib.sha256(data).hexdigest()
        path = ("p", "q", "a", "b", "a", "q", "p")
        seen = []
        with (
            tempfile.TemporaryDirectory() as d,
            World(Path(d) / "lab.db", {"agents": agents}, backend="model") as world,
        ):

            async def decide(view):
                name = view["name"]
                event = view["event"]

                def send(dst, file=None):
                    return {
                        "to": dst,
                        "text": "hello",
                        **({"attachments": [file]} if file else {}),
                    }, {}

                if name == "u":
                    self.assertNotIn("received_files", view)
                    return send("p" if event["kind"] == "start" else "done")
                if event["kind"] == "continue":
                    return send("wait")
                if event["kind"] == "dialogue":
                    await attachments.store(
                        world, view, "share", [Part(filename="hello.bin", raw=data)]
                    )
                    link = await asyncio.to_thread(
                        workspace.run,
                        str(world.path),
                        view,
                        "shell",
                        "ln -s hello.bin share/link",
                    )
                    self.assertEqual(link["exit_code"], 0)
                    with self.assertRaises(attachments.AttachmentError):
                        await attachments.collect(
                            world, view, {"to": "q", "attachments": ["share/link"]}
                        )
                    return send("q", "share/hello.bin")
                item = view["received_files"][0]
                self.assertEqual(item["message"], event["id"])
                self.assertEqual(item["sha256"], digest)
                self.assertEqual(item["sender"], event["src"])
                seen.append(name)
                if len(seen) == len(path) - 1:
                    (copy,) = await attachments.collect(
                        world, view, {"attachments": [item["path"]], "to": "q"}
                    )
                    self.assertEqual(copy.raw, data)
                    return send("u")
                return send(path[len(seen) + 1], item["path"])

            try:
                await asyncio.wait_for(world.run(decide, limit=18), 45)
                self.assertEqual(seen, list(path[1:]))
                self.assertEqual(
                    world.db.execute(
                        "SELECT count(*) FROM file_transfers WHERE sha256=?", (digest,)
                    ).fetchone()[0],
                    len(seen),
                )
            finally:
                remove_workspaces(world)
