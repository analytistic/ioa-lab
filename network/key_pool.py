"""Model credentials stay in the catalog. Only opaque slot IDs enter traces and Ray."""

import math
import re
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field

from transport import valid_key

from .experiments import ExperimentError
from .pacing import Pacer


def validate(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
        raise ExperimentError("每个模型可设置 1 至 32 个 Key")
    seen = set()
    keys = set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != {"id", "key", "enabled", "rpm"}:
            raise ExperimentError("Key 配置格式错误")
        slot, key = row["id"], row["key"]
        if (
            not isinstance(slot, str)
            or not isinstance(key, str)
            or slot in seen
            or key in keys
            or type(row["enabled"]) is not bool
            or type(row["rpm"]) is not int
            or not 1 <= row["rpm"] <= 240
            or (i == 0 and (slot != "main" or key))
            or (i and (not re.fullmatch("[0-9a-f]{32}", slot) or not valid_key(key)))
        ):
            raise ExperimentError("请检查 Key 和每分钟请求上限（1 至 240）")
        seen.add(slot)
        keys.add(key)
    if not any(row["enabled"] for row in rows):
        raise ExperimentError("至少保留一把启用的 Key")


def configure(rows, previous, primary, changed_url):
    if rows == []:
        return []
    if not isinstance(rows, list):
        raise ExperimentError("Key 列表无效")
    old = {r["id"]: r for r in previous}
    saved = []
    used = {primary}
    for i, r in enumerate(rows):
        if (
            not isinstance(r, dict)
            or not isinstance(r.get("id", ""), str)
            or not isinstance(r.get("key", ""), str)
        ):
            raise ExperimentError("Key 配置无效")
        slot, secret = r.get("id", ""), r.get("key", "").strip()
        if i == 0:
            if slot != "main" or secret or not valid_key(primary):
                raise ExperimentError("请先配置主 Key")
        else:
            if slot and slot not in old:
                raise ExperimentError("Key 配置已更新，请重新打开")
            if not secret:
                if changed_url or not slot:
                    raise ExperimentError("新增 Key 或修改接口时请填写所有新密钥")
                secret = old[slot]["key"]
            if secret in used:
                raise ExperimentError("同一把 Key 不能重复计算额度")
            used.add(secret)
            if not slot or secret != old[slot]["key"]:
                slot = uuid.uuid4().hex
        saved.append(
            {
                "id": slot,
                "key": secret,
                "enabled": r.get("enabled"),
                "rpm": r.get("rpm"),
            }
        )
    validate(saved)
    return saved


@dataclass
class Window:
    starts: deque = field(default_factory=deque)
    limited: deque = field(default_factory=deque)
    until: float = 0.0
    pacer: Pacer = field(default_factory=Pacer)

    def trim(self, now):
        while self.starts and self.starts[0] <= now - 60:
            self.starts.popleft()
        while self.limited and self.limited[0] <= now - 1800:
            self.limited.popleft()

    def ready_at(self, now, rpm):
        self.trim(now)
        at = self.until
        if self.starts:
            at = max(at, self.pacer.ready_at(self.starts[-1], rpm))
        if len(self.starts) >= rpm:
            at = max(at, self.starts[-rpm] + 60)
        return at


class KeyPool:
    """One clock per credential. Reopening a run merges its recent admissions."""

    def __init__(self):
        self.history = defaultdict(Window)
        self.routes = {}
        self.disabled = set()

    def update(self, saved):
        # Deliberately keep disabled slots' windows, even during hot edits.
        self.disabled = {m for m, v in saved.items() if not v.get("enabled", True)}
        self.routes = {
            model: [(r["id"], r["rpm"], r["enabled"]) for r in item["pool"]]
            for model, item in saved.items()
            if item.get("pool")
        }

    @property
    def capacity(self):
        return sum(
            rpm
            for m, slots in self.routes.items()
            for _, rpm, on in slots
            if on and m not in self.disabled
        )

    def restore(self, db):
        now = time.time()
        # Historical single-key requests also consume the primary slot's budget.
        for model, slot, started in db.execute(
            "SELECT model,key_slot,started FROM model_calls WHERE started>? ORDER BY started",
            (now - 60,),
        ):
            w = self.history[model, slot or "main"]
            if started not in w.starts:
                w.starts.append(started)
        for model, slot, end, until in db.execute(
            """SELECT model,key_slot,ended,cooldown_until FROM model_calls
            WHERE status='error' AND error='RateLimited' AND (ended>? OR cooldown_until>?) ORDER BY ended""",
            (now - 1800, now),
        ):
            w = self.history[model, slot or "main"]
            w.until = max(until or 0, w.until)
            if end not in w.limited:
                w.limited.append(end)
        for w in self.history.values():
            w.starts = deque(sorted(w.starts))
            w.limited = deque(sorted(w.limited))
            w.trim(now)

    def choose(self, model, now):
        # Prefer eligible slots, then the least recently used. No second wait
        # queue and no mutation until the dispatcher commits the request.
        candidates = []
        for slot, rpm, on in self.routes.get(model, ()):
            if not on:
                continue
            w = self.history[model, slot]
            delay = max(0.0, w.ready_at(now, rpm) - now)
            candidates.append((delay, w.starts[-1] if w.starts else -1, slot))
        if not candidates:
            return 0.0, ""
        delay, _, slot = min(candidates, key=lambda x: x[:2])
        return delay, slot

    def record(self, model, slot, now):
        w = self.history[model, slot or "main"]
        w.trim(now)
        w.starts.append(now)
        for name, rpm, _ in self.routes.get(model, ()):
            if name == slot:
                w.pacer.record(now, rpm)
                break

    def defer(self, model, slot, now, until):
        w = self.history[model, slot or "main"]
        w.pacer = Pacer()
        w.until = max(w.until, until)
        w.limited.append(now)

    def public(self, model):
        now = time.time()
        result = []
        for slot, rpm, on in self.routes.get(model, ()):
            w = self.history[model, slot]
            w.trim(now)
            result.append(
                {
                    "id": slot,
                    "rpm": rpm,
                    "enabled": on,
                    "actual": len(w.starts),
                    "limited": len(w.limited),
                    "cooldown": max(0, math.ceil(w.until - now)),
                }
            )
        return result
