"""Global model settings for the local control server. Never copied into a world."""

import os
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from transport import ROOT, valid_key, validate_endpoint

from . import key_pool, model_env
from .experiments import ExperimentError


def check_id(name):
    if not isinstance(name, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,127}", name
    ):
        raise ExperimentError("请输入有效的模型 ID")


@dataclass(frozen=True)
class Profile:
    model: str
    url: str
    enabled: bool = True
    key: str = field(default="", repr=False)
    max_tokens: int | None = None
    reasoning_effort: str = ""
    thinking_budget: int | None = None
    revision: int = 0
    slot: str = ""

    def options(self):
        return {
            k: v
            for k in ("max_tokens", "reasoning_effort", "thinking_budget")
            if (v := getattr(self, k))
        }

    def public(self):
        return dict(
            model=self.model,
            url=self.url,
            enabled=self.enabled,
            has_key=bool(self.key),
            revision=self.revision,
            **({"slot": self.slot} if self.slot else {}),
            **self.options(),
        )


class Catalog:
    @classmethod
    def project(cls, directory=None):
        return cls(directory or ROOT / "runs" / "dashboard", env_path=ROOT / ".env")

    def __init__(self, directory, *, env_path=None):
        # Tests and embedded controllers can use an isolated settings directory.
        if (
            env_path is None
            and Path(directory).resolve() == ROOT / "runs" / "dashboard"
        ):
            env_path = ROOT / ".env"
        self.path = Path(env_path) if env_path else Path(directory) / ".env"
        self.defaults, self.saved = model_env.load(
            self.path, Path(directory) / ".models.json"
        )
        file_base = self.defaults.get("IOA_BASE_URL", "").rstrip("/")
        process_base = os.getenv("IOA_BASE_URL", "").strip().rstrip("/")
        self.base = process_base or file_base
        if self.base:
            self.base = validate_endpoint(self.base)
        self.env_key = os.getenv("IOA_API_KEY", "").strip() if process_base else ""
        if not self.env_key and self.base == file_base:
            self.env_key = self.defaults.get("IOA_API_KEY", "")
        self.env_model = os.getenv("IOA_MODEL", "").strip() or self.defaults.get(
            "IOA_MODEL", ""
        )
        self.pool = key_pool.KeyPool()
        for name, item in self.saved.items():
            if item.get("pool"):
                primary = self.get(name).key
                if not valid_key(primary) or any(
                    r["key"] == primary for r in item["pool"][1:]
                ):
                    raise ExperimentError("Key 池的主密钥缺失或与其他密钥重复")
        self.pool.update(self.saved)
        self.presets = list(filter(None, [self.env_model]))
        if self.env_model in ("hy4", "hy4-flash"):
            self.presets += ["hy4", "hy4-flash"]

    def get(self, name, slot=""):
        item = self.saved.get(name, {}).copy()
        rows = item.pop("pool", [])
        url = item.get("url", self.base)
        key = item.get("key", "")
        if not key and url and url == self.base:
            key = self.env_key
        if slot:
            row = next((r for r in rows if r["id"] == slot and r["enabled"]), None)
            if not row:
                raise ValueError("Key slot unavailable")
            if slot != "main":
                key = row["key"]
        return Profile(**{**item, "model": name, "url": url, "key": key, "slot": slot})

    def ready(self, names):
        return bool(shutil.which("curl")) and all(
            p.model and p.enabled and p.url and valid_key(p.key)
            for p in (self.get(name) for name in set(names))
        )

    def profiles(self, names=()):
        return [
            {**self.get(n).public(), "key_pool": self.pool.public(n)}
            for n in dict.fromkeys([*self.presets, *self.saved, *names])
            if n
        ]

    def default(self):
        choices = self.profiles()
        return next(
            (p["model"] for p in choices if p["enabled"] and p["has_key"]),
            next((p["model"] for p in choices if p["enabled"]), ""),
        )

    def save(self, data):
        name = data.get("model")
        check_id(name)
        old = self.get(name)
        if data.get("revision", 0) != old.revision:
            raise ExperimentError("配置已更新，请重新打开后再修改")
        enabled = data.get("enabled")
        url, key = data.get("url", ""), data.get("key", "")
        if (
            type(enabled) is not bool
            or not isinstance(url, str)
            or not isinstance(key, str)
        ):
            raise ExperimentError("请检查模型开关、接口地址和密钥")
        try:
            url = validate_endpoint(url.strip().rstrip("/"))
        except ValueError:
            raise ExperimentError(
                "请输入 HTTPS Base URL 或本机 HTTP 地址，无需填写 /chat/completions"
            ) from None
        if url.endswith("/chat/completions"):
            url = url.removesuffix("/chat/completions")
        key = key.strip()
        if key and not valid_key(key):
            raise ExperimentError("API Key 格式无效，请只填写密钥")
        if not key:
            if url == old.url:
                key = self.saved.get(name, {}).get("key", "")
            elif name in self.saved or name in self.presets:
                raise ExperimentError("修改接口地址时请重新输入 API Key")
        inherited = url == self.base and bool(self.env_key)
        if enabled and not (key or inherited):
            raise ExperimentError("请填写该接口的 API Key")
        maximum = data.get("max_tokens")
        budget = data.get("thinking_budget")
        effort = data.get("reasoning_effort", "")
        for count in (maximum, budget):
            if count is not None and (
                type(count) is not int or count < 1 or count > 2147483647
            ):
                raise ExperimentError("Token 数须为正整数，留空使用默认值")
        if maximum and budget and budget >= maximum:
            raise ExperimentError("思考预算须小于总生成上限")
        hy = name in ("hy4", "hy4-flash", "hy4-preview")
        if hy and (budget or effort not in ("", "high", "no_think")):
            raise ExperimentError("HY4 支持默认、高、关闭思考，不支持指定思考 Token 数")
        if effort not in (
            "",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
            "no_think",
        ) or (budget and effort):
            raise ExperimentError("请选择推理强度或填写思考预算")
        profile = Profile(
            name, url, enabled, key, maximum, effort, budget, old.revision + 1
        )
        item = {k: v for k, v in asdict(profile).items() if v is not None}
        item.pop("slot")
        previous = self.saved.get(name, {}).get("pool", [])
        if previous and url != old.url and "key_pool" not in data:
            raise ExperimentError("修改接口时请重新配置 Key 池")
        rows = key_pool.configure(
            data.get("key_pool", previous),
            previous,
            key or (self.env_key if inherited else ""),
            url != old.url,
        )
        if rows:
            item["pool"] = rows
        if (
            previous
            and not rows
            and any(r["enabled"] for r in previous[1:])
            and not data.get("remove_pool")
        ):
            raise ExperimentError("请确认移除额外密钥")
        others = set()
        for other, existing in self.saved.items():
            if other != name and existing.get("pool"):
                others.add(self.get(other).key)
                others.update(r["key"] for r in existing["pool"][1:])
        if rows and others.intersection(
            [key or self.env_key, *(r["key"] for r in rows[1:])]
        ):
            raise ExperimentError("密钥已分配到另一个模型的独立额度池")
        saved = {**self.saved, name: item}
        model_env.save(self.path, self.defaults, self.saved, saved)
        self.saved = saved
        self.pool.update(saved)
