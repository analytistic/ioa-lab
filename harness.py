import json
import os
import subprocess
import sys

from transport import ROOT, complete, endpoint

os.environ.update(
    MSWEA_GLOBAL_CONFIG_DIR=str(ROOT / ".local/mini-config"), MSWEA_SILENT_STARTUP="1"
)
sys.path.insert(0, str(ROOT / ".local/mini/src"))


def parse(text):
    obj = json.loads(
        text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    )
    if (
        not isinstance(obj, dict)
        or not isinstance(obj.get("to"), str)
        or not isinstance(obj.get("text"), str)
        or not obj["text"].strip()
    ):
        raise ValueError("Expected to and text")
    if "contextId" in obj and (
        not isinstance(obj["contextId"], str) or not obj["contextId"].strip()
    ):
        raise ValueError("Invalid contextId")
    return {
        k: obj[k]
        for k in ("to", "text", "private_note", "shared_note", "contextId")
        if isinstance(obj.get(k), str)
    }


class NetworkEnv:
    def get_template_vars(self):
        return {}

    def execute(self, action):
        self.action = parse(action)
        return self.action


class ChatModel:
    def __init__(self, model):
        self.model = model

    def get_template_vars(self):
        return {}

    def query(self, messages):
        response = json.loads(
            complete(dict(model=self.model, messages=messages, stream=False))
        )
        choice = response["choices"][0]
        if choice["finish_reason"] != "stop":
            raise RuntimeError("Incomplete generation")
        self.usage = response.get("usage", {})
        content = choice["message"]["content"]
        return dict(role="assistant", content=content, extra={"actions": [content]})

    def format_observation_messages(self, *args):
        return []  # The next observation is delivered by the network scheduler.


def generate(kind, model, messages):
    if kind == "mini":
        from minisweagent.agents.default import DefaultAgent

        env = NetworkEnv()
        agent = DefaultAgent(
            ChatModel(model),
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
    payload = json.dumps(dict(messages=messages, modelId=model, baseUrl=endpoint()))
    raw = subprocess.run(
        ["node", "pi.mjs"],
        cwd=ROOT,
        input=payload,
        text=True,
        capture_output=True,
        env={**os.environ, "LAB_PYTHON": sys.executable},
        timeout=185,
    )
    if raw.returncode:
        raise RuntimeError(raw.stderr[-350:])
    result = json.loads(raw.stdout)
    return parse(result["text"]), result["usage"]
