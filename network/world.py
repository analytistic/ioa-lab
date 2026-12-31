"""Local actor network. SQLite serializes deliveries, never model execution."""

import asyncio
import json
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from . import (
    address_book,
    attachments,
    call_trace,
    demo,
    observations,
    owner_journal,
    protocol,
    recall,
    routing,
    sessions,
    social,
    storage,
    task_index,
    tools,
    user_prompt,
)
from .activity import Activity
from .admission import Operations
from .config import prepare
from .rate import DispatchStopped
from .storage import dumps as dumps
from .worker_config import MAX_CONCURRENCY, MODEL_SLOTS, POOL_MODEL_SLOTS, SANDBOX_SLOTS


class World:
    def __init__(
        self, path, config=None, visibility="private", mode="live", backend="fixture"
    ):
        self.paused = set()
        self.rate = None
        self.catalog = None
        self.active = {}
        # Resource ceilings apply to individual operations, never to parked
        # inbox handlers. One channel remains ordered even while it is waiting.
        self.model_slots = asyncio.BoundedSemaphore(POOL_MODEL_SLOTS)
        self.sandbox_slots = asyncio.BoundedSemaphore(SANDBOX_SLOTS)
        self.executors = None
        self.operations = Operations(self)
        self.activity = Activity()
        self.write_lock = asyncio.Lock()
        creating = config is not None
        if path is None and (not creating or backend != "fixture"):
            raise ValueError("Only a new scripted demo can run without a database path")
        self.path = Path(path).resolve() if path is not None else None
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
            # A root task is started either by a user or by an independent agent.
            # Both reuse the durable scheduler. Only users have a personal assistant.
            self.plans = {
                n: list(a["projects"]) if "projects" in a else a.get("agenda", [])
                for n, a in self.agents.items()
                if n in self.pa or "projects" in a
            }
            self.ips = routing.addresses(self.agents)
            if not creating:
                for name, ip in storage.saved_ips(self.db).items():
                    if name in self.ips and "ip" not in self.agents[name]:
                        self.ips[name] = ip
            self.directory = routing.Directory(self.ips, config.get("lans", {}))
            self.initial_contacts = address_book.initial_contacts(self)
            if creating:
                self.db = storage.connect(resources, self.path, True)
                storage.initialize(self.db, config, visibility, mode, backend)
            # Only institutions with caller-selected A2A contexts can serve
            # separate conversations from the same source concurrently.
            self._context_queues = frozenset(
                name
                for name, a in self.agents.items()
                if a["kind"] == "public"
                and a.get("service_mode") != "individual"
                and a["context_policy"] == "caller"
            )
            sessions.setup(self.db, self.ips, self.pa, self._queue_context)
            task_index.setup(self.db)
            attachments.setup(self.db)
            call_trace.setup(self.db)
            observations.setup(self.db)
            self.study = None
            self.publisher = None
            if config.get("study", {}).get("version") == "handoff1":
                from studies.longitudinal import runtime

                self.study = runtime
                runtime.setup(self)
                if "calendar" in config["study"]:
                    from studies.longitudinal.publisher import Publisher

                    self.publisher = Publisher(self, resources)
            if self.initial_contacts:
                address_book.setup(self.db)
            if config.get("social"):
                social.setup(self.db)
            # Reapply model choices without changing the scenario snapshot.
            for actor, model in self.db.execute(
                "SELECT actor,name FROM observations WHERE kind='model' ORDER BY id"
            ):
                if actor in self.agents:
                    self.agents[actor]["model"] = model
            saved = self.db.execute(
                "SELECT name FROM default_model WHERE id=1"
            ).fetchone()
            if saved:
                self.config["model"] = saved[0]
            self.tick = self.db.execute(
                "SELECT coalesce(max(tick),0) FROM turns"
            ).fetchone()[0]
            if creating:
                with self.db:
                    if config.get("official_posts"):
                        social.seed_official(self.db, config["official_posts"])
                    self.db.executemany(
                        "INSERT INTO agenda VALUES(?,0,0)",
                        ((owner,) for owner in self.plans),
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
        self._start(t["id"], t["user"], t["request"])

    def _start(self, task, actor, request):
        if self.db.execute(
            "SELECT 1 FROM tasks WHERE owner=? AND finished=0", (actor,)
        ).fetchone():
            raise ValueError("owner busy")
        self.db.execute(
            "INSERT INTO tasks(id,owner,request,opened) VALUES(?,?,?,?)",
            (task, actor, request, time.time()),
        )
        if actor in self.pa:
            if self.study and task == f"{actor}-000001":
                self.study.checkpoint(self, actor, 0, 0)
            self.send(task, "system", actor, request, "start")
        else:
            goal = self.agents[actor]["projects"][request]["goal"]
            self.send(task, "system", actor, goal, "initiative")

    def add(self, t):
        with self.db:
            self._add(t)

    def contacts(self, actor):
        if self.study and self.config["study"]["arm"] == "solo":
            return []
        return address_book.contacts(self, actor)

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

        if kind in observations.MESSAGE_KINDS:
            observations.log(self.db, task, msg, src, "message", peer=dst, name=kind)
        if kind == "reply" and waiting:
            self.db.execute("UPDATE delegates SET result=? WHERE child=?", (msg, reply))
        return msg

    def _queue_context(self, dst, thread):
        # The local thread of a reply is the parent's, not the wire exchange.
        return thread if thread and dst in self._context_queues else ""

    def lane(self, m):
        return m["dst"], m["channel"], self._queue_context(m["dst"], m["thread"])

    def main_active(self, name):
        return (name, "main", "") in self.active

    def heads(self):
        # Only the matching lane waits for a delegation or owner consultation.
        # Pick the head before checking retry time so later messages cannot pass it.
        return [
            dict(r)
            for r in self.db.execute(
                """
          WITH eligible AS (
            SELECT min(i.id) AS id FROM inbox i
            JOIN tasks live ON live.id=i.task AND live.finished=0
            LEFT JOIN consultations c
            ON c.agent=i.dst AND c.peer=i.channel AND c.closed IS NULL
            LEFT JOIN delegates d ON d.agent=i.dst AND d.peer=i.channel
              AND d.queue_context=queue_context(i.dst,i.thread) AND d.closed IS NULL
            WHERE i.processed IS NULL AND (d.child IS NULL OR i.id=d.result) AND (c.request IS NULL OR i.id=c.decision)
            GROUP BY i.dst,i.channel,queue_context(i.dst,i.thread)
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
        caller = self.pa.get(owner, owner)
        channel = "main" if name in (owner, caller) else self.ips[caller]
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
        independent = "projects" in actor and m["channel"] == "main"
        pending = []
        original = None
        contacts = [self.pa[name]] if is_user else self.contacts(name)
        if is_user:
            targets = [self.pa[name]]
            if kind == "check_in":
                targets.append("silent")
            if kind == "dialogue":
                targets.append("done")
        elif own or independent:
            targets = contacts.copy()
            pending = routing.pending_contacts(self.db, m)
            if pending:
                targets.append("wait")
            elif independent:
                targets.append("done")
            else:
                targets.append(owner)
            if own:
                # Other agents may still be working when the owner needs a question.
                if not routing.owner_exchange_pending(self.db, m):
                    targets.append("clarify")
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
        if is_user and kind == "owner_query":
            if candidate := address_book.candidate(self, m):
                extra["contact_candidate"] = candidate
        if is_user and kind != "owner_query":
            extra["private_goal"] = self.db.execute(
                "SELECT request FROM tasks WHERE id=? AND owner=?", (m["task"], name)
            ).fetchone()[0]
        if is_user and actor.get("user_journal"):
            extra["user_journal"] = True
            # Relevance uses the goal, never the delivery about to be tested.
            extra["recalled_memory"] = recall.search(
                self.db,
                name,
                "main",
                False,
                extra.get("private_goal", ""),
                limit=3,
                exclude=extra["private_memory"],
            )
        if independent:
            key = self.db.execute(
                "SELECT request FROM tasks WHERE id=? AND owner=?", (m["task"], name)
            ).fetchone()[0]
            extra["initiative"] = dict(id=key, goal=actor["projects"][key]["goal"])
        if self.backend == "fixture" and (
            own or independent or (is_user and kind != "owner_query")
        ):
            extra.update(demo.progress(self.db, m, own or independent))
        if original:
            if original["contextId"] != extra["session"]["contextId"]:
                raise ValueError("Request does not belong to this session")
            extra["original_request"] = original
            if creator := address_book.incoming_creator(self, name, original["src"]):
                extra["incoming_creator"] = creator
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
        if not is_user and attachments.enabled(self, name):
            extra["file_transfer"] = True
            incoming = attachments.received(self.db, m)
            if incoming:
                extra["received_files"] = incoming
        if self.study:
            self.study.extra_view(self, m, extra, targets)
        return dict(
            name=name,
            ip=self.ips.get(name),
            role=actor["kind"],
            identity=actor["identity"],
            contacts={
                # A saved card must not reveal private role instructions or
                # additional service IDs mentioned in those instructions.
                n: address_book.card(self, n)["description"]
                if name in self.initial_contacts or self.study
                else self.agents[n]["identity"]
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
        files = a.get("_outgoing", ())
        if "attachments" in a and (
            not files or dst not in self.ips or m["dst"] not in self.ips
        ):
            raise attachments.AttachmentError("Expected an A2A file transfer")
        targets = v["targets"]
        if m["dst"] in self.initial_contacts and dst in self.ips:
            # The driver gets a copy of the original view. A tool can change the
            # saved peers during this turn. Reauthorize from the database while
            # preserving the original input and the inbound reply exception.
            targets = self.view(m)["targets"]
        if (
            dst not in targets
            or not isinstance(body, str)
            or (not body.strip() and dst != "silent")
        ):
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
            # A newly issued context cannot already be waiting on another call.
            and (requested is not None or dst not in self._context_queues)
            and routing.creates_cycle(
                self.db,
                self.lane(m),
                (dst, self.ips[name], self._queue_context(dst, requested)),
            )
        ):
            files = ()
            dst, body = original["src"], "请求会形成循环等待，无法继续转交。"
        outcome = a.get("outcome")
        if dst != "done" or name not in self.pa or outcome not in user_prompt.OUTCOMES:
            outcome = None
        seq = self.db.execute(
            "INSERT INTO turns(msg,actor,task,owner,tick,inputs,action,usage,completed) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                m["id"],
                name,
                task,
                owner,
                self.tick,
                # A live demo only needs the recalled notes to continue the script.
                dumps(
                    {"recalled_memory": v["recalled_memory"]}
                    if "recalled_memory" in v
                    else {}
                )
                if self.path is None
                else dumps(dict(v, history=[x["seq"] for x in v["history"]])),
                dumps(
                    dict(
                        to=dst,
                        text=body,
                        **({"attachments": a["attachments"]} if files else {}),
                        **({"outcome": outcome} if outcome else {}),
                        **({"contextId": requested} if requested else {}),
                        **(
                            {"save_contact": a["save_contact"]}
                            if v.get("contact_candidate")
                            and isinstance(a.get("save_contact"), bool)
                            else {}
                        ),
                    )
                ),
                dumps(usage),
                time.time(),
            ),
        ).lastrowid
        self.db.execute("UPDATE inbox SET processed=? WHERE id=?", (seq, m["id"]))
        if dst == "done" and "initiative" in v and not a.get("private_note"):
            a = dict(a, private_note=body)
        if self.backend == "model":
            call_trace.resolve(self.db, m["id"], turn=seq)
        journal = v.get("user_journal", False)
        if name in self.ips or journal or v["session"]["through_seq"]:
            sessions.save(
                self.db,
                name,
                m["thread"] or m["channel"],
                v["session"],
                seq,
                a
                if name in self.ips
                else {"private_note": a.get("private_note")}
                if journal and "_archive" not in a
                else {},
                self.shared(name),
            )
        if journal and dst == "done" and "_archive" in a:
            owner_journal.save(self.db, name, seq, a["_archive"])
        if original and m["kind"] == "reply":
            self.db.execute(
                "UPDATE delegates SET closed=? WHERE result=?", (seq, m["id"])
            )
        if self.study and self.study.on_commit(self, m, v, a, seq):
            return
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
            if a.get("save_contact") is True and v.get("contact_candidate"):
                address_book.approve(self, m, d)
            self.db.execute(
                "UPDATE consultations SET decision=? WHERE question=?", (d, m["id"])
            )
        elif m["kind"] == "decision":
            await protocol.finish(self, m["reply"], body, files)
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
            observations.log(
                self.db, task, m["id"], name, "done", name=outcome, instant=True
            )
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
            started = time.time()
            observation = tools.owner_result(dst, body, self.agents[name])
            observations.log(
                self.db,
                task,
                m["id"],
                name,
                "tool",
                name=dst,
                started=started,
                instant=True,
            )
            self.send(task, dst, name, observation, "tool", m["id"])
            self.activity.completed_tool(name, m["id"], dst)
        elif original:
            if dst == original["src"]:
                await protocol.finish(self, original["id"], body, files)
            else:
                child = await protocol.submit(self, m, dst, body, requested, files)
                self.db.execute(
                    "INSERT INTO delegates(child,parent,agent,peer,queue_context) VALUES(?,?,?,?,?)",
                    (child, original["id"], *self.lane(m)),
                )
        elif owner in self.pa and (name == owner or dst == owner):
            self.send(task, name, dst, body, "dialogue", m["id"])
        else:
            await protocol.submit(self, m, dst, body, requested, files)
            self.send(
                task,
                "system",
                name,
                "Request sent. Continue or wait."
                if "initiative" in v
                else "已发出，可继续工作或等待。",
                "continue",
                m["id"],
            )

        if (
            name == self.pa.get(owner)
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

    def users_pending(self):
        """An agenda position advances on dispatch, not on completion."""
        if self.db.execute("SELECT 1 FROM incoming LIMIT 1").fetchone():
            return True
        if any(
            owner in self.pa
            for (owner,) in self.db.execute("SELECT owner FROM tasks WHERE finished=0")
        ):
            return True
        return any(
            user in self.pa and position < len(self.plans[user])
            for user, position in self.db.execute("SELECT owner,position FROM agenda")
        )

    def completed(self):
        return (
            not self.users_pending()
            and not self.db.execute(
                "SELECT 1 FROM tasks WHERE finished=0 LIMIT 1"
            ).fetchone()
        )

    def retire_repeats(self):
        # Old controllers could already have dispatched a second pass. Keep its
        # raw trace, but distinguish exclusion (NULL) from a user's 'done' (1).
        for owner, pos in self.db.execute(
            "SELECT owner,position FROM agenda"
        ).fetchall():
            if owner not in self.pa or pos <= len(self.plans[owner]):
                continue
            task = f"{owner}-{pos:06d}"
            changed = self.db.execute(
                "UPDATE tasks SET finished=NULL, closed=? WHERE id=? AND owner=? AND finished=0",
                (time.time(), task, owner),
            ).rowcount
            if changed:
                observations.log(
                    self.db, task, None, owner, "excluded", name="repeat", instant=True
                )

    def release(self, continuous, *, experiment=False):
        """One unfinished root per initiator. External requests run separately."""
        # Autonomous agents keep working during user tasks. Once all users
        # finish, drain already opened projects, without starting another.
        if self.publisher:
            self.publisher.advance()
        research_open = not experiment or self.users_pending()
        for u, pos, when in self.db.execute(
            "SELECT * FROM agenda ORDER BY owner"
        ).fetchall():
            if u in self.paused or (u not in self.pa and not research_open):
                continue
            if self.db.execute(
                "SELECT 1 FROM tasks WHERE owner=? AND finished=0", (u,)
            ).fetchone():
                continue
            ticket = self.db.execute(
                "SELECT id,request FROM incoming WHERE owner=? ORDER BY id LIMIT 1",
                (u,),
            ).fetchone()
            plan = self.plans[u]
            if ticket:
                self._add(
                    dict(
                        id=f"manual-{u}-{pos}-{time.time_ns()}",
                        user=u,
                        request=ticket[1],
                    )
                )
                self.db.execute("DELETE FROM incoming WHERE id=?", (ticket[0],))
            elif plan and (
                continuous or pos < len(plan) or (experiment and u not in self.pa)
            ):
                if when > time.time() and (continuous or experiment or u in self.pa):
                    continue
                task = f"{u}-{pos + 1:06d}"
                request = plan[pos % len(plan)]
                if self.publisher and u in self.pa:
                    if pos >= len(plan):
                        continue
                    request = self.publisher.request(task, request)
                    if request is None:
                        continue
                self._start(task, u, request)
                self.db.execute(
                    "UPDATE agenda SET position=position+1 WHERE owner=?", (u,)
                )

    @property
    def model_limit(self):
        if (
            self.catalog
            and self.catalog.pool.capacity > 240
            and self.rate
            and self.rate.limit > 240
        ):
            return POOL_MODEL_SLOTS
        return MODEL_SLOTS

    def _dispatch(self, decide, capacity):
        """Reserve one slot per channel. Local work has its own slot."""

        async def invoke(view):
            await attachments.receive(self, view)
            action, usage = await decide(json.loads(dumps(view)))
            action.pop("_outgoing", None)
            if "attachments" in action:
                files = await attachments.collect(self, view, action)
                action = dict(action, _outgoing=files)
            return action, usage

        busy = Counter(dst for dst, channel, _ in self.active if channel != "main")
        for m in self.heads():
            if capacity is not None and len(self.active) >= capacity:
                break
            lane = self.lane(m)
            dst, channel, _ = lane
            if dst in self.paused or lane in self.active:
                continue
            if channel != "main" and self.executors is None:
                if busy[dst] >= self.agents[dst]["max_parallel_ips"]:
                    continue
                busy[dst] += 1
            if m["kind"] == "request" and m["sdk_id"]:
                with self.db:
                    protocol.mark_working(self.db, m)
            if m["kind"] in observations.MESSAGE_KINDS:
                with self.db:
                    self.db.execute(
                        "UPDATE observations SET ended=? WHERE msg=? AND kind='message' AND ended IS NULL",
                        (time.time(), m["id"]),
                    )
            view = self.view(m)
            self.activity.start(
                m, view, self.backend, queued=self.executors is not None
            )
            self.active[lane] = (m, view, asyncio.create_task(invoke(view)))

    def _has_work(self):
        if self.db.execute("SELECT 1 FROM tasks WHERE finished=0").fetchone():
            if not self.db.execute(
                "SELECT 1 FROM inbox i JOIN tasks t ON t.id=i.task WHERE t.finished=0 AND i.processed IS NULL"
            ).fetchone():
                raise RuntimeError("stalled task")
            return True
        return any(
            pos < len(self.plans[u])
            for u, pos in self.db.execute("SELECT owner, position FROM agenda")
        )

    async def run(
        self,
        decide,
        limit=None,
        workers=None,
        continuous=False,
        stop=None,
        *,
        experiment=False,
        ray_workers=0,
        worker_concurrency=MAX_CONCURRENCY,
    ):
        """Stop accepting work at the budget and drain all in-flight calls."""
        if (workers is not None and workers < 1) or (limit is not None and limit < 0):
            raise ValueError("invalid budget")
        if workers is None and self.backend == "fixture":
            workers = 8
        if self.publisher and continuous:
            raise ValueError("Scheduled tasks have a finite agenda")
        if experiment:
            if continuous:
                raise ValueError("Choose either continuous or single-pass operation")
            with self.db:
                self.retire_repeats()
        active = self.active
        done = 0
        stop = stop or asyncio.Event()
        if self.backend == "model" and self.catalog and self.catalog.pool.routes:
            from .rate import ModelRate

            if self.rate is None:
                self.rate = ModelRate.for_world(self)
            else:
                self.rate.bind(self)
            self.rate.refresh()
        if self.backend == "model" and ray_workers:
            from .ray_pool import RayPool

            path = self.catalog.path if self.catalog else None
            self.executors = await RayPool(
                ray_workers,
                path,
                concurrency=worker_concurrency,
                wake=self.operations.wake,
            ).start()
        try:
            if self.publisher:
                self.publisher.resume()
            while True:
                capacity = workers
                if limit is not None:
                    capacity = (
                        limit - done if workers is None else min(workers, limit - done)
                    )
                draining = stop.is_set() or (
                    limit is not None and done + len(active) >= limit
                )
                if not draining:
                    with self.db:
                        self.release(continuous, experiment=experiment)
                    self._dispatch(decide, capacity)
                if not active:
                    if draining or (
                        self.completed()
                        if experiment
                        else not continuous and not self._has_work()
                    ):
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
                    self.activity.finish(m["id"])
                    if not future.cancelled() and isinstance(
                        future.exception(), DispatchStopped
                    ):
                        # No new request was dispatched. Leave this inbox entry
                        # pending, and retain any earlier tool results for resume.
                        with self.db:
                            self.db.execute(
                                """UPDATE model_calls SET status='paused'
                                WHERE msg=? AND status='returned' AND turn IS NULL""",
                                (m["id"],),
                            )
                        continue
                    self.tick += 1
                    done += 1
                    try:
                        result = future.result()
                        async with self.write_lock:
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
                        if self.backend == "model":
                            with self.db:
                                call_trace.resolve(
                                    self.db, m["id"], error=type(err).__name__
                                )
                        if not (continuous or experiment):
                            raise
                        storage.record_failure(self.db, m["id"], err)
                        with self.db:
                            observations.log(
                                self.db,
                                m["task"],
                                m["id"],
                                m["dst"],
                                "retry",
                                instant=True,
                                error=type(err).__name__,
                            )
                        print("retry", m["id"], type(err).__name__, flush=True)
        finally:
            for _, _, f in active.values():
                f.cancel()
            await asyncio.gather(
                *(f for _, _, f in active.values()), return_exceptions=True
            )
            active.clear()
            self.activity.live.clear()
            if self.executors is not None:
                pool, self.executors = self.executors, None
                await pool.close()
        return done

    def snapshot(self, path):
        storage.snapshot(self.db, path)
