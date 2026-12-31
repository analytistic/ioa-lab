import asyncio
import json
import os
import subprocess
import sys

from transport import RATE_LIMIT_EXIT, ROOT, RateLimited, complete, endpoint

os.environ.update(
    MSWEA_GLOBAL_CONFIG_DIR=str(ROOT / ".local/mini-config"), MSWEA_SILENT_STARTUP="1"
)
sys.path.insert(0, str(ROOT / ".local/mini/src"))


class IncompleteGeneration(RuntimeError):
    """A provider ended its response before a complete action was available."""


class AdapterFailure(RuntimeError):
    """The local adapter did not return a response."""


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate action field")
    return obj


def parse(text):
    obj = json.loads(
        text.strip().removeprefix("```json").removeprefix("```").removesuffix("```"),
        object_pairs_hook=unique_fields,
    )
    if (
        not isinstance(obj, dict)
        or not isinstance(obj.get("to"), str)
        or not obj["to"].strip()
        or not isinstance(obj.get("text"), str)
        or (not obj["text"].strip() and obj["to"] != "silent")
    ):
        raise ValueError("Expected to and text")
    if "contextId" in obj and (
        not isinstance(obj["contextId"], str) or not obj["contextId"].strip()
    ):
        raise ValueError("Invalid contextId")
    action = {
        k: obj[k]
        for k in ("to", "text", "private_note", "shared_note", "contextId")
        if isinstance(obj.get(k), str)
    }
    if "attachments" in obj:
        paths = obj["attachments"]
        if not isinstance(paths, list) or not all(
            isinstance(p, str) and p.strip() for p in paths
        ):
            raise ValueError("Expected a list of workspace paths")
        if paths:
            action["attachments"] = paths
    if isinstance(obj.get("save_contact"), bool):
        action["save_contact"] = obj["save_contact"]
    if obj["to"] == "done" and isinstance(obj.get("outcome"), str):
        action["outcome"] = obj["outcome"]
    if obj["to"] in ("list_tasks", "browse_posts", "search_posts") and isinstance(
        obj.get("pageToken"), str
    ):
        action["pageToken"] = obj["pageToken"]
    return action


class NetworkEnv:
    def get_template_vars(self):
        return {}

    def execute(self, action):
        self.action = parse(action)
        return self.action


class ChatModel:
    def __init__(self, model, capture=None, profile=None):
        self.profile = profile
        self.model = model
        self.capture = capture

    def get_template_vars(self):
        return {}

    def query(self, messages):
        response = json.loads(
            complete(
                dict(model=self.model, messages=messages, stream=False),
                profile=self.profile,
            )
        )
        choice = response["choices"][0]
        if self.capture is not None:
            self.capture.update(
                output=choice.get("message", {}).get("content"),
                usage=response.get("usage"),
            )
        if choice["finish_reason"] != "stop":
            raise IncompleteGeneration("Incomplete generation")
        self.usage = response.get("usage", {})
        content = choice["message"]["content"]
        return dict(role="assistant", content=content, extra={"actions": [content]})

    def format_observation_messages(self, *args):
        return []  # The next observation is delivered by the network scheduler.


def generate(kind, model, messages, *, capture=None, profile=None):
    if kind == "mini":
        from minisweagent.agents.default import DefaultAgent

        env = NetworkEnv()
        agent = DefaultAgent(
            ChatModel(model, capture, profile),
            env,
            system_template="",
            instance_template="",
            context={"context_class": "full"},
        )
        agent.add_messages(*messages)
        agent.step()
        return env.action, agent.model.usage
    if kind != "pi":
        raise ValueError(kind)
    env, payload = pi_input(model, messages, profile)
    raw = subprocess.run(
        ["node", "pi.mjs"],
        cwd=ROOT,
        input=payload,
        text=True,
        capture_output=True,
        env=env,
        timeout=185,
    )
    return pi_result(raw.returncode, raw.stdout, capture)


def pi_input(model, messages, profile):
    env = {**os.environ, "LAB_PYTHON": sys.executable}
    if profile:
        # Only this request's child processes receive the selected credentials.
        env.update(IOA_BASE_URL=profile.url, IOA_API_KEY=profile.key)
        if getattr(profile, "slot", ""):
            env["IOA_POOL_REQUEST"] = "1"
    payload = json.dumps(
        dict(
            messages=messages,
            modelId=model,
            baseUrl=profile.url if profile else endpoint(),
            options=profile.options() if profile else {},
        )
    )
    return env, payload


async def async_pi(model, messages, profile, capture):
    """Run a single Pi adapter without parking a thread on the node process."""
    env, payload = pi_input(model, messages, profile)
    proc = await asyncio.create_subprocess_exec(
        "node",
        "pi.mjs",
        cwd=ROOT,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(185):
            output, _ = await proc.communicate(payload.encode())
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    return pi_result(proc.returncode, output, capture)


def pi_result(returncode, stdout, capture):
    if returncode == RATE_LIMIT_EXIT:
        delay = json.loads(stdout or "null")
        raise RateLimited(retry_after=delay)
    if returncode:
        raise AdapterFailure("Pi adapter failed")
    result = json.loads(stdout)
    if capture is not None:
        capture.update(output=result["text"], usage=result["usage"])
    if result.get("stopReason", "stop") != "stop":
        raise IncompleteGeneration("Incomplete generation")
    return parse(result["text"]), result["usage"]
