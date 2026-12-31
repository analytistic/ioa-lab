"""Local reference lookup and per-context cache for successful web requests."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing

from . import workspace

CACHE_SECONDS = 1800


def references(node, v):
    if v["role"] == "public" or workspace.owner_channel(v):
        return node.get("knowledge", {})
    return {}


def lookup(docs, query, *, search_terms=None):
    terms = set(re.findall(r"[a-z0-9]+", query[:200].lower()))
    terms.update(re.findall(r"(?=([\u4e00-\u9fff]{2}))", query[:200]))
    if not terms and query.strip():
        terms.add(query.strip()[:200].lower())
    phrase = query.strip()[:200].lower()
    hits = []
    for name, text in docs.items():
        # Search translations are scoped to this document and exact visible line.
        # They affect ranking only and never become part of a returned passage.
        aliases = (search_terms or {}).get(name, {})
        for n, paragraph in enumerate(text.splitlines(), 1):
            if not paragraph.strip():
                continue
            content = (name + " " + paragraph).lower()
            if paragraph in aliases:
                content += " " + aliases[paragraph].lower()
            score = sum(len(t) ** 2 for t in terms if t in content)
            if score:
                # Closely related manuals often share exactly the same words.
                # Prefer a full phrase match before breaking ties by document.
                hits.append((phrase in content, score, name, n, paragraph[:1000]))
    return dict(
        results=[
            dict(document=name, line=n, text=line)
            for _, _, name, n, line in sorted(hits, reverse=True)[:4]
        ]
    )


def web(database, v, tool, text):
    if tool not in workspace.WEB:
        raise ValueError("Unknown web tool")
    text = text.strip()
    if tool == "web_search":
        text = " ".join(text.split())
    if not text or len(text) > (300 if tool == "web_search" else 4096):
        return dict(error="Invalid web input")
    key = hashlib.sha256(
        json.dumps(
            ["ioa-work-" + workspace.context_key(database, v), tool, text]
        ).encode()
    ).hexdigest()
    with closing(sqlite3.connect(database, timeout=10)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS web_cache(key TEXT PRIMARY KEY,ts REAL,result TEXT)"
        )
        row = db.execute(
            "SELECT result FROM web_cache WHERE key=? AND ts>?",
            (key, time.time() - CACHE_SECONDS),
        ).fetchone()
        if row:
            return dict(json.loads(row[0]), cached=True)
        result = workspace.run(database, v, tool, text)
        if "error" not in result:
            with db:
                now = time.time()
                db.execute("DELETE FROM web_cache WHERE ts<=?", (now - CACHE_SECONDS,))
                db.execute(
                    "INSERT OR REPLACE INTO web_cache VALUES(?,?,?)",
                    (key, now, json.dumps(result)),
                )
        return result
