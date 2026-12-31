"""Scenario defaults and validation for new and restored experiments."""

from .tools import MODEL_TOOLS, OWNER_TOOLS

RESERVED = {
    "ask_owner",
    "file_work",
    "report_blocker",
    "clarify",
    "silent",
    "start",
    "done",
    "wait",
    "system",
    "continue",
    *OWNER_TOOLS,
    *MODEL_TOOLS,
}


def prepare(config, visibility, *, restoring=False):
    """Normalize once, keeping defaults for pre-policy databases."""
    config.setdefault("context_policy", "peer" if restoring else "caller")
    if type(config.get("social", False)) is not bool:
        raise ValueError("social")
    if config["context_policy"] not in ("caller", "peer"):
        raise ValueError("Invalid context_policy")
    agents = config["agents"]
    if "official_posts" in config:
        posts = config["official_posts"]
        if (
            not config.get("social")
            or not isinstance(posts, dict)
            or set(posts) != {n for n, a in agents.items() if a["kind"] == "public"}
            or any(
                not isinstance(body, str) or not body.strip() or len(body) > 800
                for body in posts.values()
            )
        ):
            raise ValueError("Expected one official post per public agent")
    for a in agents.values():
        if restoring and a["kind"] == "expert":
            a["kind"] = "public"
        if a["kind"] == "agent":
            a["kind"] = "personal" if a.get("owner") else "public"
    for key in ("history_limit", "session_chars", "max_hops", "max_subrequests"):
        if type(config.get(key, 1)) is not int or config.get(key, 1) < 1:
            raise ValueError(key)
    owners = {}
    for name, a in agents.items():
        for key in ("user_checkins", "user_journal", "shared_memory", "web"):
            if key in a and type(a[key]) is not bool:
                raise ValueError(key)
        if "user_journal" in a and a["kind"] != "user":
            raise ValueError("user_journal")
        docs = a.get("knowledge", {})
        if (
            not isinstance(docs, dict)
            or not all(isinstance(t, str) for t in docs.values())
            or (docs and a["kind"] == "user")
        ):
            raise ValueError("knowledge")
        if "service_mode" in a and (
            a["kind"] != "public"
            or a["service_mode"] not in ("individual", "organization")
        ):
            raise ValueError("service_mode")
        if "projects" in a:
            projects = a["projects"]
            if (
                a.get("service_mode") != "individual"
                or "owner" in a
                or "agenda" in a
                or not isinstance(projects, dict)
                or not projects
                or any(
                    not key.strip()
                    or not isinstance(p, dict)
                    or any(
                        not isinstance(p.get(k), str) or not p[k].strip()
                        for k in ("title", "goal")
                    )
                    for key, p in projects.items()
                )
                or type(a.get("pause", 5)) is not int
                or a.get("pause", 5) < 0
            ):
                raise ValueError("Invalid independent projects or pause")
        if a.get("service_mode") == "individual":
            a.setdefault("shared_memory", True)
            a.setdefault("context_policy", "peer")
        if "context_policy" in a and (
            a["kind"] == "user" or a["context_policy"] not in ("caller", "peer")
        ):
            raise ValueError("context_policy")
        if a["kind"] != "user":
            a.setdefault("context_policy", config["context_policy"])
            a.setdefault(
                "shared_memory",
                visibility == "shared" or (restoring and a["kind"] == "personal"),
            )
            a.setdefault("max_parallel_ips", 5)
        cap = a.get("max_parallel_ips", 5)
        if type(cap) is not int or cap < 1:
            raise ValueError("max_parallel_ips must be a positive integer")
        if (
            not name
            or name in RESERVED
            or a["kind"] not in ("user", "personal", "public")
        ):
            raise ValueError(name)
        if a["kind"] == "user" and a.get("owner", name) != name:
            raise ValueError("invalid user")
        if a["kind"] == "personal":
            u = a["owner"]
            if u not in agents or agents[u]["kind"] != "user" or u in owners:
                raise ValueError("owner must have one assistant")
            owners[u] = name
    if set(owners) != {n for n, a in agents.items() if a["kind"] == "user"}:
        raise ValueError("missing assistant")
    return owners
