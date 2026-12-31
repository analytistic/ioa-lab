"""Official A2A 1.0 JSON-RPC bindings over the lab's durable work queue."""

from contextlib import asynccontextmanager

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.client.errors import A2AClientError
from a2a.helpers import (
    get_artifact_text,
    get_message_text,
    new_task_from_user_message,
    new_text_artifact,
    new_text_message,
)
from a2a.server.request_handlers import RequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.types.a2a_pb2 import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    GetTaskRequest,
    ListTasksRequest,
    Role,
    SendMessageRequest,
    Task,
    TaskState,
)
from a2a.utils.errors import (
    A2AError,
    ContentTypeNotSupportedError,
    InvalidParamsError,
    TaskNotCancelableError,
    UnsupportedOperationError,
)
from a2a.utils.task import apply_history_length, validate_history_length
from starlette.applications import Starlette

from . import attachments, task_index
from .task_index import load as load


def card(name, agent, base, files=False):
    modes = attachments.MODES if files else ["text/plain"]
    description = agent["identity"]
    return AgentCard(
        name=agent.get("label", name),
        description=description,
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url=base + "/rpc", protocol_binding="JSONRPC", protocol_version="1.0"
            )
        ],
        capabilities=AgentCapabilities(),
        default_input_modes=modes,
        default_output_modes=modes,
        skills=[
            AgentSkill(
                id=name,
                name=agent.get("label", name),
                description=description,
                tags=[agent["kind"]],
            )
        ],
    )


def message(body, context_id=None):
    return new_text_message(text=body, role=Role.ROLE_USER, context_id=context_id)


class Endpoint(RequestHandler):
    """Identity comes from the bound lab connection, never from message text."""

    def __init__(self, world, caller, receiver, root=None, parent=None):
        self.world = world
        self.caller = caller
        self.receiver = receiver
        self.root = root
        self.parent = parent
        self.scope = task_index.caller_scope(world.db, caller, root, parent)

    def app(self, base):
        info = card(
            self.receiver,
            self.world.agents[self.receiver],
            base,
            attachments.enabled(self.world, self.receiver),
        )
        return Starlette(
            routes=[
                *create_agent_card_routes(info),
                *create_jsonrpc_routes(self, "/rpc"),
            ]
        )

    async def on_message_send(self, params, context):
        msg = params.message
        if msg.role != Role.ROLE_USER or not msg.message_id or msg.task_id:
            raise InvalidParamsError("Expected a new user message")
        files = [p for p in msg.parts if not p.HasField("text")]
        if files:
            if not attachments.enabled(self.world, self.receiver):
                raise ContentTypeNotSupportedError()
            try:
                attachments.validate(files)
            except attachments.AttachmentError as exc:
                raise ContentTypeNotSupportedError() from exc
        body = get_message_text(msg)
        if not body.strip():
            raise InvalidParamsError("Empty request")
        job = new_task_from_user_message(msg)
        try:
            mid = self.world.send(
                self.root,
                self.caller,
                self.receiver,
                body,
                "request",
                self.parent,
                context_id=msg.context_id or None,
                job=job,
            )
            attachments.register(self.world.db, mid, files)
        except ValueError as exc:
            raise InvalidParamsError(str(exc)) from exc
        return job

    async def on_get_task(self, params, context):
        validate_history_length(params)
        return apply_history_length(
            load(self.world.db, params.id, self.caller, self.receiver, self.scope),
            params,
        )

    async def on_cancel_task(self, params, context):
        raise TaskNotCancelableError()

    async def unsupported(self, params, context):
        raise UnsupportedOperationError()

    async def on_list_tasks(self, params, context):
        return task_index.list_tasks(
            self.world.db, params, self.caller, self.receiver, self.scope
        )

    on_get_extended_agent_card = unsupported
    on_create_task_push_notification_config = on_get_task_push_notification_config = (
        unsupported
    )
    on_list_task_push_notification_configs = on_delete_task_push_notification_config = (
        unsupported
    )

    async def on_message_send_stream(self, params, context):
        raise UnsupportedOperationError()
        yield

    on_subscribe_to_task = on_message_send_stream


@asynccontextmanager
async def connect(endpoint):
    # Real SDK client and JSON-RPC serialization; no listening port per agent.
    base = "http://ioa.local"
    transport = httpx.ASGITransport(app=endpoint.app(base))
    try:
        async with httpx.AsyncClient(transport=transport, trust_env=False) as http:
            info = await A2ACardResolver(http, base).get_agent_card()
            client = ClientFactory(
                ClientConfig(httpx_client=http, streaming=False, polling=True)
            ).create(info)
            yield client
    except (A2AError, A2AClientError, httpx.HTTPError) as exc:
        raise RuntimeError("A2A request failed") from exc


async def history_page(world, view, peer, token=""):
    """Only expose summaries from peers the current turn can contact."""
    if (
        view["role"] == "user"
        or peer not in view["targets"]
        or peer not in view["contacts"]
        or peer == view.get("original_request", {}).get("src")
        or not isinstance(token, str)
    ):
        return dict(error="Invalid peer or page token")
    event = view["event"]
    endpoint = Endpoint(world, view["name"], peer, event["task"], event["id"])
    try:
        async with connect(endpoint) as client:
            page = await client.list_tasks(
                ListTasksRequest(page_size=10, page_token=token, history_length=1)
            )
    except RuntimeError:
        return dict(error="Cannot list tasks. Check the peer and page token.")
    return dict(
        tasks=[
            dict(
                taskId=t.id,
                contextId=t.context_id,
                status=TaskState.Name(t.status.state),
                request=get_message_text(t.history[0])[:100] if t.history else "",
            )
            for t in page.tasks
        ],
        totalSize=page.total_size,
        nextPageToken=page.next_page_token,
    )


async def submit(world, event, dst, body, requested, files=()):
    endpoint = Endpoint(world, event["dst"], dst, event["task"], event["id"])
    request = SendMessageRequest(message=message(body, requested))
    request.message.parts.extend(files)
    async with connect(endpoint) as client:
        responses = [r async for r in client.send_message(request)]
    result = responses[0].task
    row = world.db.execute(
        "SELECT id FROM inbox WHERE sdk_id=? AND kind='request'", (result.id,)
    ).fetchone()
    if not row:
        raise RuntimeError("A2A did not submit a task")
    return row[0]


def mark_working(db, event):
    job = Task.FromString(event["sdk_task"])
    task_index.update(db, event["id"], job, TaskState.TASK_STATE_WORKING)


async def finish(world, request, body, files=()):
    row = world.db.execute(
        "SELECT * FROM inbox WHERE id=? AND kind='request'", (request,)
    ).fetchone()
    if not row["sdk_id"]:  # pre-SDK task outstanding at upgrade
        if files:
            raise attachments.AttachmentError("Legacy request is text-only")
        return world.send(row["task"], row["dst"], row["src"], body, "reply", request)
    job = Task.FromString(row["sdk_task"])
    job.artifacts.append(new_text_artifact("result", body))
    job.artifacts[-1].parts.extend(files)
    task_index.update(world.db, request, job, TaskState.TASK_STATE_COMPLETED)
    async with connect(
        Endpoint(world, row["src"], row["dst"], row["task"], row["reply"])
    ) as client:
        completed = await client.get_task(GetTaskRequest(id=job.id))
    mid = world.send(
        row["task"],
        row["dst"],
        row["src"],
        get_artifact_text(completed.artifacts[0]),
        "reply",
        request,
    )
    received = [p for a in completed.artifacts for p in a.parts if p.HasField("raw")]
    if received != list(files):
        raise attachments.AttachmentError("A2A file mismatch")
    attachments.register(world.db, mid, received)
    return mid
