"""Simulated LAN ingress and request/reply routing. No host networking."""

from ipaddress import IPv4Address
from urllib.parse import quote


def addresses(agents):
    agents = {n: a for n, a in agents.items() if a["kind"] != "user"}
    ips = {name: str(IPv4Address(a["ip"])) for name, a in agents.items() if "ip" in a}
    occupied = set(ips.values())
    if len(occupied) != len(ips):
        raise ValueError("duplicate IP")
    next_ip = IPv4Address("10.0.0.1")
    for name in sorted(agents):
        if name not in ips:
            while str(next_ip) in occupied:
                next_ip += 1
            ips[name] = str(next_ip)
            next_ip += 1
    return ips


class Directory:
    def __init__(self, ips, lans):
        self.ips = ips
        self.by_ip = {ip: agent for agent, ip in ips.items()}
        self.lan = {}
        self.exits = {}
        self.services = set()
        used = set(ips.values())
        for label, spec in lans.items():
            ip = str(IPv4Address(spec["gateway"]))
            if not label or ip in used:
                raise ValueError("Invalid or duplicate LAN gateway")
            used.add(ip)
            self.exits[label] = ip
            members = spec["members"]
            services = spec.get("services", [])
            if (
                not isinstance(members, list)
                or not members
                or not isinstance(services, list)
                or not set(services) <= set(members)
            ):
                raise ValueError("Invalid LAN members or services")
            for n in members:
                if n not in ips or n in self.lan:
                    raise ValueError("Expected an agent in exactly one LAN")
                self.lan[n] = label
            self.services.update(services)

    def session(self, receiver, channel):
        if channel == "main":
            return dict(contextId=context_id(receiver), ip=None)
        caller = self.by_ip[channel]
        visible = self.address(caller, receiver)
        data = dict(contextId=context_id(receiver, caller), ip=visible)
        if visible != channel:
            data["peer"] = caller
        return data

    def contacts(self, actor):
        return [
            n
            for n in self.ips
            if n != actor
            and (
                n not in self.lan
                or n in self.services
                or self.lan.get(actor) == self.lan[n]
            )
        ]

    def address(self, actor, observer):
        group = self.lan.get(actor)
        if group and group != self.lan.get(observer):
            return self.exits[group]
        return self.ips.get(actor)


def chain(db, request):
    # Follow only the current call chain, not other requests on this task.
    path = []
    while request is not None:
        row = db.execute(
            "SELECT i.src, d.parent FROM inbox i LEFT JOIN delegates d ON d.child=i.id WHERE i.id=?",
            (request,),
        ).fetchone()
        path.append(row[0])
        request = row[1]
    return path


def creates_cycle(db, lane, target):
    # Separate tasks can form a wait cycle even if neither repeats an ancestor.
    waits = {
        tuple(r[:3]): tuple(r[3:])
        for r in db.execute("""
        SELECT d.agent,d.peer,d.queue_context,i.dst,i.channel,queue_context(i.dst,i.thread)
        FROM delegates d JOIN inbox i ON i.id=d.child
        WHERE d.closed IS NULL AND d.result IS NULL""")
    }
    seen = {lane}
    while target not in seen:
        seen.add(target)
        if target not in waits:
            return False
        target = waits[target]
    return True


def context_id(receiver, caller=None):
    """A directed conversation. Main channels never collide with agent calls."""
    key = quote(receiver, safe="")
    return f"{key}/main" if caller is None else f"{key}/from/{quote(caller, safe='')}"


def identifiers(message):
    """Derive both sides of an exchange from durable inbox keys, including old runs."""
    if message["kind"] == "request":
        caller, receiver, request = message["src"], message["dst"], message["id"]
    elif message["kind"] == "reply":
        caller, receiver, request = message["dst"], message["src"], message["reply"]
    else:
        return {}
    exchange = message["exchange"] if "exchange" in message.keys() else None
    return {
        "taskId": message["sdk_id"] or f"req-{request}",
        "contextId": exchange or context_id(receiver, caller),
    }


def check_context(db, caller, receiver, scope, requested):
    """A receiver issues opaque IDs. Only a reply to this caller scope grants reuse."""
    if requested is None:
        return
    if (
        not isinstance(requested, str)
        or not db.execute(
            """
        SELECT 1 FROM inbox WHERE kind='reply' AND dst=? AND coalesce(thread,channel)=?
        AND src=? AND exchange=? AND processed IS NOT NULL
        """,
            (caller, scope, receiver, requested),
        ).fetchone()
    ):
        raise ValueError("Unknown or inaccessible contextId")


def recent_contexts(db, message, targets):
    """Offer returned IDs in the caller's current thread, including the current reply."""
    rows = db.execute(
        """
        SELECT r.src,r.exchange,q.body FROM inbox r JOIN inbox q ON q.id=r.reply
        WHERE r.kind='reply' AND r.dst=? AND coalesce(r.thread,r.channel)=?
        AND r.exchange IS NOT NULL AND (r.processed IS NOT NULL OR r.id=?)
        ORDER BY r.id DESC LIMIT 48
        """,
        (message["dst"], message["thread"] or message["channel"], message["id"]),
    )
    found = {}
    for peer, key, body in rows:
        if peer in targets:
            found.setdefault(key, dict(to=peer, contextId=key, request=body[:100]))
    return list(found.values())[:12]


def active_request(db, message):
    """Resume the parent after a nested call or after consulting the owner."""
    kind = message["kind"]
    if kind == "request":
        request = message
    else:
        if kind == "reply":
            parent = db.execute(
                "SELECT parent FROM delegates WHERE result=?", (message["id"],)
            ).fetchone()[0]
        elif kind == "decision":
            parent = message["reply"]
        else:
            raise ValueError("Unexpected remote event")
        request = db.execute(
            "SELECT * FROM inbox WHERE id=? AND task=? AND dst=? AND channel=? AND thread IS ? AND kind='request'",
            (
                parent,
                message["task"],
                message["dst"],
                message["channel"],
                message["thread"],
            ),
        ).fetchone()
        if request is None:
            raise ValueError("Missing parent request")
    return {k: request[k] for k in ("id", "src", "body")} | identifiers(request)


def remote_targets(db, config, original, contacts, kind, personal):
    targets = [original["src"]]
    if kind == "decision":
        return targets
    parent = original["id"]
    path = chain(db, parent)
    count = db.execute(
        "SELECT count(*) FROM delegates WHERE parent=?", (parent,)
    ).fetchone()[0]
    if len(path) < config.get("max_hops", 4) and count < config.get(
        "max_subrequests", 3
    ):
        targets.extend(n for n in contacts if n not in path)
    if personal:
        targets.append("ask_owner")
    return targets


def owner_exchange_pending(db, m):
    """Keep one outstanding owner dialogue. A check-in is a private reminder."""
    return (
        db.execute(
            """SELECT 1 FROM inbox WHERE task=? AND id!=? AND processed IS NULL
           AND kind IN ('clarify','dialogue') LIMIT 1""",
            (m["task"], m["id"]),
        ).fetchone()
        is not None
    )


def pending_contacts(db, m):
    name, owner = m["dst"], m["owner"]
    pending = [
        r[0]
        for r in db.execute(
            """SELECT src FROM inbox WHERE task=? AND dst=? AND channel='main' AND processed IS NULL AND kind IN ('reply','tool','continue') AND id!=?""",
            (m["task"], name, m["id"]),
        )
    ]
    # Only direct requests belong to this channel. A delegated call stays
    # outstanding until its final reply is queued, even across restarts.
    pending.extend(
        r[0]
        for r in db.execute(
            """
        SELECT q.dst FROM inbox q WHERE q.task=? AND q.src=? AND q.kind='request'
        AND NOT EXISTS (SELECT 1 FROM inbox r WHERE r.kind='reply' AND r.reply=q.id)
        """,
            (m["task"], name),
        )
    )
    if (
        owner_exchange_pending(db, m)
        or db.execute(
            "SELECT 1 FROM inbox WHERE task=? AND kind='check_in' AND processed IS NULL",
            (m["task"],),
        ).fetchone()
    ):
        pending.append(owner)
    return pending
