"""Local actor network. SQLite serializes deliveries, never model execution."""

import asyncio
import json
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from . import demo, protocol, recall, routing, sessions, storage, task_index, tools
from .config import prepare
from .storage import dumps as dumps


class World:
    def __init__(
        self, path, config=None, visibility="private", mode="live", backend="fixture"
    ):
        self.paused = set()
        self.active = {}
        self.path = Path(path).resolve()
        creating = config is not None
        with ExitStack() as resources:
            if creating:
                if (
                    visibility not in ("private", "shared")
                    or mode != "live"
                    or backend not in ("fixture", "model")
                ):
                    raise ValueError("unknown setting")
                config = json.loads(dumps(config))
            else:
                self.db = storage.connect(resources, self.path, False)
                config, visibility, mode, backend = storage.settings(self.db)
            self.visibility, self.mode, self.backend = visibility, mode, backend
            self.config = config
            self.agents = config["agents"]
            self.pa = prepare(config, visibility, restoring=not creating)
            self.ips = routing.addresses(self.agents)
            if not creating:
                for name, ip in storage.saved_ips(self.db).items():
                    if name in self.ips and "ip" not in self.agents[name]:
                        self.ips[name] = ip
            self.directory = routing.Directory(self.ips, config.get("lans", {}))
            if creating:
                self.db = storage.connect(resources, self.path, True)
                storage.initialize(self.db, config, visibility, mode, backend)
            sessions.setup(self.db, self.ips, self.pa)
            task_index.setup(self.db)
            self.tick = self.db.execute(
                "SELECT coalesce(max(tick),0) FROM turns"
            ).fetchone()[0]
            if creating:
                with self.db:
                    self.db.executemany(
                        "INSERT INTO agenda VALUES(?,0,0)",
                        ((owner,) for owner in self.pa),
                    )
                    for task in config.get("tasks", []):
                        self._add(task)
            self._resources = resources.pop_all()

    def close(self):
        self._resources.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _add(self, t):
        if t["user"] not in self.pa or not t["id"] or not t["request"].strip():
            raise ValueError("invalid task")
        if self.db.execute(
            "SELECT 1 FROM tasks WHERE owner=? AND finished=0", (t["user"],)
        ).fetchone():
            raise ValueError("owner busy")
        self.db.execute(
            "INSERT INTO tasks(id,owner,request,opened) VALUES(?,?,?,?)",
            (t["id"], t["user"], t["request"], time.time()),
        )
        self.send(t["id"], "system", t["user"], t["request"], "start")

    def add(self, t):
        with self.db:
            self._add(t)

    def context_policy(self, receiver):
        return self.agents[receiver]["context_policy"]

    def send(
        self, task, src, dst, body, kind, reply=None, *, context_id=None, job=None
    ):
        thread = exchange = sdk_id = payload = scope = state = updated = None
        if context_id is not None and kind != "request":
            raise ValueError("contextId is only valid for outgoing requests")
        channel = "main"
        if kind in ("dialogue", "clarify", "owner_query", "decision"):
            agent, user = (src, dst) if src in self.ips else (dst, src)
            if agent not in self.ips or self.agents[agent].get("owner") != user:
                raise ValueError("Invalid owner channel")
        if kind == "request":
            if dst not in self.ips or src not in self.ips:
                raise ValueError("Users are not addressable")
            if dst not in self.directory.contacts(src):
                raise ValueError("Destination is not published")
            channel = self.ips[src]
            scope = task_index.caller_scope(self.db, src, task, reply)
            peer = self.context_policy(dst) == "peer"
            if (
                peer
                and context_id is not None
                and context_id != routing.context_id(dst, src)
            ):
                raise ValueError("Unknown or inaccessible contextId")
            routing.check_context(self.db, src, dst, scope, context_id)
            if job is None:
                job = protocol.new_task_from_user_message(
                    protocol.message(body, context_id)
                )
            if peer:
                job.context_id = routing.context_id(dst, src)
            else:
                thread = job.context_id
            exchange = job.context_id
            sdk_id = job.id
            state = job.status.state
            updated = time.time_ns()
            job.status.timestamp.FromNanoseconds(updated)
            payload = job.SerializeToString()
        if kind == "reply":
            request = self.db.execute(
                "SELECT exchange,sdk_id FROM inbox WHERE id=? AND task=? AND src=? AND dst=? AND kind='request' AND processed IS NOT NULL",
                (reply, task, dst, src),
            ).fetchone()
            if (
                not request
                or self.db.execute(
                    "SELECT 1 FROM inbox WHERE reply=? AND kind='reply'", (reply,)
                ).fetchone()
            ):
                raise ValueError("Unmatched or duplicate reply")
            exchange, sdk_id = request
            waiting = self.db.execute(
                "SELECT d.peer,i.thread FROM delegates d JOIN inbox i ON i.id=d.parent WHERE d.child=? AND d.closed IS NULL",
                (reply,),
            ).fetchone()
            if waiting:
                channel, thread = waiting
        if kind == "decision":
            channel, thread = self.db.execute(
                "SELECT channel,thread FROM inbox WHERE id=? AND dst=? AND kind='request'",
                (reply, dst),
            ).fetchone()
        msg = self.db.execute(
            "INSERT INTO inbox(task,src,dst,body,kind,reply,created,channel,thread,exchange,sdk_id,sdk_task,sdk_scope,sdk_state,sdk_updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                task,
                src,
                dst,
                body,
                kind,
                reply,
                time.time(),
                channel,
                thread,
                exchange,
                sdk_id,
                payload,
                scope,
                state,
                updated,
            ),
        ).lastrowid

        if kind == "reply" and waiting:
            self.db.execute("UPDATE delegates SET result=? WHERE child=?", (msg, reply))
        return msg

    def lane(self, m):
        return m["dst"], m["channel"]

    def heads(self):
        # A consultation suspends its peer only. Its continuation takes precedence
        # over newer requests on the same channel, even after process restart.
        return [
            dict(r)
            for r in self.db.execute(
                """
          WITH eligible AS (
            SELECT min(i.id) AS id FROM inbox i LEFT JOIN consultations c
            ON c.agent=i.dst AND c.peer=i.channel AND c.closed IS NULL
            LEFT JOIN delegates d ON d.agent=i.dst AND d.peer=i.channel AND d.closed IS NULL
            WHERE i.processed IS NULL AND (d.child IS NULL OR i.id=d.result) AND (c.request IS NULL OR i.id=c.decision)
            GROUP BY i.dst,i.channel
          )
          SELECT i.*,t.owner FROM inbox i JOIN tasks t ON t.id=i.task
          WHERE i.id IN (SELECT id FROM eligible) AND t.finished=0
          AND NOT EXISTS(SELECT 1 FROM failures f WHERE f.msg=i.id AND f.retry>?)
          ORDER BY i.id""",
                (time.time(),),
            )
        ]

    def shared(self, name):
        return name in self.ips and self.agents[name]["shared_memory"]

    def context(self, name, channel, thread=None):
        data = sessions.context(
            self.db, name, thread or channel, self.shared(name), self.config
        )
        # Use the same persisted address mapping for history, notes and file scope.
        data["session"].update(self.directory.session(name, channel))
        if thread:
            data["session"]["contextId"] = thread
        return data

    def history(self, name, owner):
        channel = (
            "main" if name in (owner, self.pa[owner]) else self.ips[self.pa[owner]]
        )
        # Inspection only. Never merge separate conversations into one history.
        thread = None
        if channel != "main" and self.context_policy(name) == "caller":
            last = self.db.execute(
                "SELECT thread FROM inbox WHERE dst=? AND channel=? AND kind='request' ORDER BY id DESC LIMIT 1",
                (name, channel),
            ).fetchone()
            if last is None:
                return []
            thread = last[0]
        return self.context(name, channel, thread)["history"]

    def view(self, m):
        name, owner = m["dst"], m["owner"]
        actor = self.agents[name]
        kind = m["kind"]
        is_user = actor["kind"] == "user"
        own = actor["kind"] == "personal" and m["channel"] == "main"
        pending = []
        original = None
        contacts = [self.pa[name]] if is_user else self.directory.contacts(name)
        if is_user:
            targets = [self.pa[name]]
            if kind == "check_in":
                targets.append("silent")
            if kind == "dialogue":
                targets.append("done")
        elif own:
            targets = contacts.copy()
            pending = routing.pending_contacts(self.db, m)
            if pending:
                targets.append("wait")
            else:
                targets.extend([owner, "clarify"])
            targets.extend(tools.OWNER_TOOLS)
        else:
            original = routing.active_request(self.db, m)
            targets = routing.remote_targets(
                self.db,
                self.config,
                original,
                contacts,
                kind,
                actor["kind"] == "personal",
            )
        files = actor.get("files", {}) if own or actor["kind"] == "public" else {}
        extra = self.context(name, m["channel"], m["thread"])
        if actor["kind"] == "public":
            extra["service_mode"] = actor.get("service_mode", "organization")
        if not is_user:
            extra["recalled_memory"] = recall.automatic(self.db, m, original, extra)
            peers = set(targets).intersection(contacts)
            if original:
                peers.discard(original["src"])
            fixed = sorted(p for p in peers if self.context_policy(p) == "peer")
            if fixed:
                extra["fixedContacts"] = fixed
            if peers and (
                self.config["context_policy"] == "caller" or peers.difference(fixed)
            ):
                extra["availableContexts"] = routing.recent_contexts(
                    self.db, m, peers.difference(fixed)
                )
        if is_user and kind != "owner_query":
            extra["private_goal"] = self.db.execute(
                "SELECT request FROM tasks WHERE id=? AND owner=?", (m["task"], name)
            ).fetchone()[0]
        if self.backend == "fixture" and (own or (is_user and kind != "owner_query")):
            extra.update(demo.progress(self.db, m, own))
        if original:
            if original["contextId"] != extra["session"]["contextId"]:
                raise ValueError("Request does not belong to this session")
            extra["original_request"] = original
        if own:
            extra["owner_consultations"] = [
                dict(r)
                for r in self.db.execute(
                    """
            SELECT q.body question,d.body answer FROM consultations c
            JOIN inbox q ON q.id=c.question LEFT JOIN inbox d ON d.id=c.decision
            WHERE c.agent=? ORDER BY c.request DESC LIMIT 8""",
                    (name,),
                )
            ][::-1]
        return dict(
            name=name,
            ip=self.ips.get(name),
            role=actor["kind"],
            identity=actor["identity"],
            contacts={
                n: self.agents[n]["identity"]
                for n in contacts
                if n in self.agents and self.agents[n]["kind"] != "user"
            },
            targets=targets,
            files=list(files) if own else files,
            event=dict(
                {k: m[k] for k in ["id", "task", "src", "body", "kind", "reply"]},
                src_ip=self.directory.address(m["src"], name)
                if m["src"] in self.ips and name in self.ips
                else None,
                dst_ip=self.ips.get(name),
                **routing.identifiers(m),
            ),
            **extra,
            pending=pending,
        )

    async def commit(self, m, v, result):
        a, usage = result
        dst, body = a["to"], a["text"]
        if dst not in v["targets"] or not isinstance(body, str) or not body.strip():
            raise ValueError(f"invalid action {m['id']} -> {dst}")
        name, task, owner = m["dst"], m["task"], m["owner"]
        original = v.get("original_request")
        requested = a.get("contextId")
        if "contextId" in a and (
            not isinstance(requested, str)
            or not requested
            or dst not in self.ips
            or name not in self.ips
            or (original and dst == original["src"])
        ):
            raise ValueError("Only new delegations can specify contextId")
        if (
            original
            and dst in self.ips
            and dst != original["src"]
            and routing.creates_cycle(self.db, self.lane(m), (dst, self.ips[name]))
        ):
            dst, body = original["src"], "请求会形成循环等待，无法继续转交。"
        seq = self.db.execute(
            "INSERT INTO turns(msg,actor,task,owner,tick,inputs,action,usage,completed) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                m["id"],
                name,
                task,
                owner,
                self.tick,
                dumps(dict(v, history=[x["seq"] for x in v["history"]])),
                dumps(
                    dict(
                        to=dst,
                        text=body,
                        **({"contextId": requested} if requested else {}),
                    )
                ),
                dumps(usage),
                time.time(),
            ),
        ).lastrowid
        self.db.execute("UPDATE inbox SET processed=? WHERE id=?", (seq, m["id"]))
        if name in self.ips or v["session"]["through_seq"]:
            sessions.save(
                self.db,
                name,
                m["thread"] or m["channel"],
                v["session"],
                seq,
                a if name in self.ips else {},
                self.shared(name),
            )
        if original and m["kind"] == "reply":
            self.db.execute(
                "UPDATE delegates SET closed=? WHERE result=?", (seq, m["id"])
            )
        if dst == "ask_owner":
            q = self.send(
                task,
                name,
                self.agents[name]["owner"],
                body,
                "owner_query",
                original["id"],
            )
            self.db.execute(
                "INSERT INTO consultations(request,task,agent,peer,question) VALUES(?,?,?,?,?)",
                (original["id"], task, name, m["channel"], q),
            )
        elif m["kind"] == "owner_query":
            d = self.send(task, name, dst, body, "decision", m["reply"])
            self.db.execute(
                "UPDATE consultations SET decision=? WHERE question=?", (d, m["id"])
            )
        elif m["kind"] == "decision":
            await protocol.finish(self, m["reply"], body)
            self.db.execute(
                "UPDATE consultations SET closed=? WHERE decision=?", (seq, m["id"])
            )
        elif dst == "clarify":
            self.send(task, name, owner, body, "clarify", m["id"])
        elif dst == "silent":
            # Wake a waiting assistant without forwarding the user's private thought.
            self.send(
                task, "system", self.pa[owner], "请继续处理。", "continue", m["id"]
            )
        elif dst == "done":
            self.db.execute(
                "UPDATE tasks SET finished=1,closed=? WHERE id=?", (time.time(), task)
            )
            self.db.execute(
                "UPDATE agenda SET next_at=? WHERE owner=?",
                (time.time() + self.agents[owner].get("pause", 5), owner),
            )
        elif dst == "wait":
            return
        elif dst in tools.OWNER_TOOLS:
            observation = tools.owner_result(dst, body, self.agents[name])
            self.send(task, dst, name, observation, "tool", m["id"])
        elif original:
            if dst == original["src"]:
                await protocol.finish(self, original["id"], body)
            else:
                child = await protocol.submit(self, m, dst, body, requested)
                self.db.execute(
                    "INSERT INTO delegates(child,parent,agent,peer) VALUES(?,?,?,?)",
                    (child, original["id"], name, m["channel"]),
                )
        elif name == owner or dst == owner:
            self.send(task, name, dst, body, "dialogue", m["id"])
        else:
            await protocol.submit(self, m, dst, body, requested)
            self.send(
                task, "system", name, "已发出，可继续工作或等待。", "continue", m["id"]
            )

        if (
            name == self.pa[owner]
            and m["channel"] == "main"
            and (dst in self.ips or dst in tools.OWNER_TOOLS)
        ):
            # One private opportunity to intervene per task, durable over restarts.
            if (
                self.agents[owner].get("user_checkins", self.backend == "model")
                and not self.db.execute(
                    "SELECT 1 FROM inbox WHERE task=? AND kind='check_in'", (task,)
                ).fetchone()
            ):
                self.send(
                    task,
                    "system",
                    owner,
                    "任务进行中。现在有需要补充或询问的内容吗？",
                    "check_in",
                )

    def release(self, continuous):
        """Only reveal a user's next assignment when their current task ends."""
        for u, pos, when in self.db.execute(
            "SELECT * FROM agenda ORDER BY owner"
        ).fetchall():
            if u in self.paused:
                continue
            if self.db.execute(
                "SELECT 1 FROM tasks WHERE owner=? AND finished=0", (u,)
            ).fetchone():
                continue
            ticket = self.db.execute(
                "SELECT id,request FROM incoming WHERE owner=? ORDER BY id LIMIT 1",
                (u,),
            ).fetchone()
            plan = self.agents[u].get("agenda", [])
            if ticket:
                self._add(
                    dict(
                        id=f"manual-{u}-{pos}-{time.time_ns()}",
                        user=u,
                        request=ticket[1],
                    )
                )
                self.db.execute("DELETE FROM incoming WHERE id=?", (ticket[0],))
            elif plan and when <= time.time() and (continuous or pos < len(plan)):
                self._add(
                    dict(id=f"{u}-{pos + 1:06d}", user=u, request=plan[pos % len(plan)])
                )
                self.db.execute(
                    "UPDATE agenda SET position=position+1 WHERE owner=?", (u,)
                )

    def _dispatch(self, decide, capacity):
        """Reserve one slot per channel. The owner channel has its own slot."""

        async def invoke(view):
            return await decide(json.loads(dumps(view)))

        busy = Counter(dst for dst, channel in self.active if channel != "main")
        for m in self.heads():
            if len(self.active) >= capacity:
                break
            lane = self.lane(m)
            dst, channel = lane
            if dst in self.paused or lane in self.active:
                continue
            if channel != "main":
                if busy[dst] >= self.agents[dst]["max_parallel_ips"]:
                    continue
                busy[dst] += 1
            if m["kind"] == "request" and m["sdk_id"]:
                with self.db:
                    protocol.mark_working(self.db, m)
            view = self.view(m)
            self.active[lane] = (m, view, asyncio.create_task(invoke(view)))

    def _has_work(self):
        if self.db.execute("SELECT 1 FROM tasks WHERE finished=0").fetchone():
            if not self.db.execute(
                "SELECT 1 FROM inbox WHERE processed IS NULL"
            ).fetchone():
                raise RuntimeError("stalled task")
            return True
        return any(
            pos < len(self.agents[u].get("agenda", []))
            for u, pos in self.db.execute("SELECT owner, position FROM agenda")
        )

    async def run(self, decide, limit=None, workers=8, continuous=False, stop=None):
        """Stop accepting work at the budget and drain all in-flight calls."""
        if workers < 1 or (limit is not None and limit < 0):
            raise ValueError("invalid budget")
        active = self.active
        done = 0
        stop = stop or asyncio.Event()
        try:
            while True:
                capacity = workers if limit is None else min(workers, limit - done)
                draining = stop.is_set() or (
                    limit is not None and done + len(active) >= limit
                )
                if not draining:
                    with self.db:
                        self.release(continuous)
                    self._dispatch(decide, capacity)
                if not active:
                    if draining or (not continuous and not self._has_work()):
                        break
                    await asyncio.sleep(0.1)
                    continue
                await asyncio.wait(
                    [x[2] for x in active.values()],
                    timeout=0.2,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                ready = sorted(
                    (x for x in active.values() if x[2].done()),
                    key=lambda x: x[0]["id"],
                )
                for m, v, future in ready:
                    del active[self.lane(m)]
                    self.tick += 1
                    done += 1
                    try:
                        result = future.result()
                        with self.db:
                            await self.commit(m, v, result)
                            self.db.execute(
                                "DELETE FROM failures WHERE msg=?", (m["id"],)
                            )
                    except (
                        RuntimeError,
                        ValueError,
                        OSError,
                        TimeoutError,
                        KeyError,
                        TypeError,
                    ) as err:
                        if not continuous:
                            raise
                        storage.record_failure(self.db, m["id"], err)
                        print("retry", m["id"], type(err).__name__, flush=True)
        finally:
            for _, _, f in active.values():
                f.cancel()
            await asyncio.gather(
                *(f for _, _, f in active.values()), return_exceptions=True
            )
            active.clear()
        return done

    def snapshot(self, path):
        storage.snapshot(self.db, path)
