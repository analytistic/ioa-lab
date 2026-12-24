"""An assistant's saved contacts are distinct from network reachability and social follows."""

import json
import time

from . import observations
from .storage import dumps

TOOLS = {
    "find_agent": "Fetch one public card by exact, case-sensitive ID or @ID. No lookup by name, role or keyword. Use an ID you learned from a contact, post or incoming message.",
    "add_contact": "Save one reachable agent by exact ID or @ID in your own address book. The next prompt includes updated contacts and targets.",
    "remove_contact": "Remove one ID from your address book. This does not block incoming calls or erase history.",
}


def initial_contacts(world):
    configured = world.config.get("personal_contacts")
    # Earlier snapshots stored only additions to the full set of organizations.
    preload = world.config.get("preload_organizations", True)
    if type(preload) is not bool:
        raise ValueError("preload_organizations must be boolean")
    if not preload and configured is None:
        raise ValueError("preload_organizations=false requires personal_contacts")
    if configured is None:
        return {}
    if not isinstance(configured, dict) or not configured.keys() <= set(
        world.pa.values()
    ):
        raise ValueError("personal_contacts must map assistant IDs to known peers")
    initial = {}
    for actor in world.pa.values():
        reachable = world.directory.contacts(actor)
        known = configured.get(actor, [])
        if not isinstance(known, list) or any(peer not in reachable for peer in known):
            raise ValueError("Unknown or unreachable initial contact")
        initial[actor] = frozenset(
            peer
            for peer in reachable
            if peer in known
            or (
                preload
                and world.agents[peer]["kind"] == "public"
                and world.agents[peer].get("service_mode", "organization")
                == "organization"
            )
        )
    return initial


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS contact_edits(
            actor TEXT, peer TEXT, saved INTEGER NOT NULL,
            PRIMARY KEY(actor,peer));
        CREATE TABLE IF NOT EXISTS contact_actions(
            id INTEGER PRIMARY KEY, actor TEXT, task TEXT, msg INTEGER, tool TEXT,
            input TEXT, result TEXT, created REAL, event INTEGER);
        CREATE INDEX IF NOT EXISTS contact_events ON contact_actions(event);
        """)


def contacts(world, actor):
    reachable = world.directory.contacts(actor)
    if actor not in world.initial_contacts:
        return reachable
    edits = dict(
        world.db.execute("SELECT peer,saved FROM contact_edits WHERE actor=?", (actor,))
    )
    return [
        peer
        for peer in reachable
        if edits.get(peer, peer in world.initial_contacts[actor])
    ]


def card(world, peer):
    agent = world.agents[peer]
    return {
        "id": peer,
        "name": agent.get("label", peer),
        "role": agent.get(
            "service_mode",
            "organization" if agent["kind"] == "public" else agent["kind"],
        ),
        "description": agent.get("card_description")
        or agent.get("identity", "").split(". ")[0],
    }


def lookup(world, actor, text):
    peer = text.strip().removeprefix("@")
    if peer not in world.directory.contacts(actor):
        return {"results": [], "hint": "Use one exact ID from an available source."}
    return {"results": [card(world, peer)]}


def refresh(world, view, message):
    # Refresh the eligible peers using the same delegation and session rules
    # as the initial dispatch, including the original caller for a reply.
    fresh = world.view(message)
    for field in (
        "contacts",
        "targets",
        "availableContexts",
        "fixedContacts",
        "incoming_creator",
    ):
        if field in fresh:
            view[field] = fresh[field]
        else:
            view.pop(field, None)


async def execute(world, view, tool, text):
    actor = view["name"]
    if actor not in world.initial_contacts or tool not in TOOLS:
        raise ValueError("Address book unavailable")
    text = text.strip()
    if tool != "find_agent":
        text = text.removeprefix("@")
    msg = view["event"]["id"]
    async with world.write_lock:
        db = world.db
        with db:
            message = db.execute(
                """SELECT i.*,t.owner FROM inbox i JOIN tasks t ON t.id=i.task
                                     WHERE i.id=? AND i.processed IS NULL""",
                (msg,),
            ).fetchone()
            if not message or message["dst"] != actor:
                raise ValueError("Invalid address book principal")
            if not text or len(text) > 180:
                result = {"error": "Supply one exact agent ID."}
            elif tool == "find_agent":
                result = lookup(world, actor, text)
            elif message["kind"] == "decision":
                result = {
                    "error": "The owner has decided. Reply without editing contacts."
                }
            elif text not in world.directory.contacts(actor):
                result = {"error": "Agent not reachable. Check the ID with find_agent."}
            else:
                result = edit(world, actor, text, tool == "add_contact")
                refresh(world, view, message)
            record(world, actor, message["task"], msg, tool, text, result)
            return result


def edit(world, actor, peer, saved):
    changed = saved != (peer in contacts(world, actor))
    if changed:
        world.db.execute(
            "INSERT OR REPLACE INTO contact_edits VALUES(?,?,?)",
            (actor, peer, int(saved)),
        )
    return {"id": peer, "saved": saved, "changed": changed}


def record(world, actor, task, msg, tool, text, result, *, owner_approved=False):
    event = None
    if world.backend == "fixture" or owner_approved:
        event = observations.log(
            world.db, task, msg, actor, "tool", name=tool, instant=True
        )
    world.db.execute(
        """INSERT INTO contact_actions(actor,task,msg,tool,input,result,created,event)
           VALUES(?,?,?,?,?,?,?,?)""",
        (actor, task, msg, tool, text, dumps(result), time.time(), event),
    )


def incoming_creator(world, actor, peer):
    if (
        actor in world.initial_contacts
        and world.agents[peer].get("creator_focus")
        and peer in world.directory.contacts(actor)
    ):
        return {**card(world, peer), "saved": peer in contacts(world, actor)}
    return None


def candidate(world, message):
    """Resolve a pending owner consultation from its original request, never from the text."""
    actor = message["src"]
    if actor not in world.initial_contacts or world.pa.get(message["dst"]) != actor:
        return None
    row = world.db.execute(
        """
        SELECT r.src FROM consultations c JOIN inbox r ON r.id=c.request
        WHERE c.question=? AND c.agent=? AND c.request=? AND c.decision IS NULL
          AND r.dst=c.agent AND r.kind='request' AND r.task=?""",
        (message["id"], actor, message["reply"], message["task"]),
    ).fetchone()
    if row:
        sender = incoming_creator(world, actor, row[0])
        if sender and not sender["saved"]:
            return sender
    return None


def approve(world, message, decision):
    sender = candidate(world, message)
    if sender is None:
        return
    actor, peer = message["src"], sender["id"]
    result = edit(world, actor, peer, True)
    result["source"] = "owner"
    record(
        world,
        actor,
        message["task"],
        decision,
        "add_contact",
        peer,
        result,
        owner_approved=True,
    )


def event_detail(db, event):
    row = db.execute(
        "SELECT input,result FROM contact_actions WHERE event=?", (event,)
    ).fetchone()
    return {"input": row["input"], "result": json.loads(row["result"])} if row else {}
