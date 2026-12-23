import tempfile
import unittest
from pathlib import Path

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import get_artifact_text, new_text_message
from a2a.types.a2a_pb2 import (
    GetTaskRequest,
    ListTasksRequest,
    Role,
    SendMessageRequest,
    TaskState,
)
from a2a.utils.errors import TaskNotFoundError

from network.gateway import Gateway, scenario
from network.protocol import Endpoint, connect, history_page, load
from network.world import World


class Interop(unittest.IsolatedAsyncioTestCase):
    async def test_resume(self):
        base = "http://lab.local"

        async def client_for(world):
            transport = httpx.ASGITransport(app=Gateway(world, "venue").app(base))
            http = await self.enterAsyncContext(
                httpx.AsyncClient(transport=transport, trust_env=False)
            )
            info = await A2ACardResolver(http, base).get_agent_card()
            self.assertEqual(info.supported_interfaces[0].protocol_version, "1.0")
            return ClientFactory(
                ClientConfig(httpx_client=http, streaming=False)
            ).create(info)

        async def call(client, ctx=None):
            req = SendMessageRequest(
                message=new_text_message(
                    "请核对完成时限。", context_id=ctx, role=Role.ROLE_USER
                )
            )
            responses = [s async for s in client.send_message(req)]
            job = responses[0].task
            self.assertEqual(job.status.state, TaskState.TASK_STATE_COMPLETED)
            self.assertIn("Entry times:", get_artifact_text(job.artifacts[0]))
            return job

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "demo.db"
            with World(path, scenario()) as w:
                a = await call(await client_for(w))
            with World(path, None) as w:
                client = await client_for(w)
                self.assertEqual(a, await client.get_task(GetTaskRequest(id=a.id)))
                with self.assertRaises(TaskNotFoundError):
                    load(w.db, a.id, "access", "venue")
                b = await call(client, a.context_id)
                c = await call(client)
                self.assertNotEqual(a.id, b.id)
                self.assertEqual(a.context_id, b.context_id)
                self.assertNotEqual(a.context_id, c.context_id)

                first = await client.list_tasks(
                    ListTasksRequest(page_size=1, history_length=0)
                )
                self.assertEqual(first.total_size, 3)
                self.assertEqual(first.tasks[0].id, c.id)
                self.assertFalse(first.tasks[0].history)
                self.assertFalse(first.tasks[0].artifacts)
                self.assertTrue(first.next_page_token)
                second = await client.list_tasks(
                    ListTasksRequest(
                        page_token=first.next_page_token, include_artifacts=True
                    )
                )
                self.assertEqual(list(second.tasks), [b, a])
                self.assertFalse(second.next_page_token)
                same = await client.list_tasks(
                    ListTasksRequest(
                        context_id=a.context_id,
                        status=TaskState.TASK_STATE_COMPLETED,
                        status_timestamp_after=b.status.timestamp,
                    )
                )
                self.assertEqual([t.id for t in same.tasks], [b.id])
                empty = await client.list_tasks(
                    ListTasksRequest(status=TaskState.TASK_STATE_WORKING)
                )
                self.assertEqual(empty.total_size, 0)

                def nested(job):
                    root, parent = w.db.execute(
                        "SELECT task,id FROM inbox WHERE sdk_id=? AND kind='request'",
                        (job.id,),
                    ).fetchone()
                    return Endpoint(w, "venue", "access", root, parent)

                async with connect(nested(a)) as sub:
                    visible = await sub.list_tasks(ListTasksRequest())
                    self.assertEqual(visible.total_size, 2)
                other = nested(c)
                async with connect(other) as sub:
                    self.assertEqual(
                        (await sub.list_tasks(ListTasksRequest())).total_size, 1
                    )
                    hidden = await sub.list_tasks(
                        ListTasksRequest(context_id=visible.tasks[0].context_id)
                    )
                    self.assertEqual(hidden.total_size, 0)
                with self.assertRaises(TaskNotFoundError):
                    await other.on_get_task(
                        GetTaskRequest(id=visible.tasks[0].id), None
                    )
                view = dict(
                    role="public",
                    name="venue",
                    targets=["access"],
                    contacts={"access": "Entry"},
                    event=dict(id=other.parent, task=other.root),
                )
                summary = await history_page(w, view, "access")
                self.assertEqual(summary["totalSize"], 1)
                self.assertIn("entry", summary["tasks"][0]["request"])
                self.assertIn("error", await history_page(w, view, "supply"))
                self.assertNotIn("artifacts", summary["tasks"][0])
