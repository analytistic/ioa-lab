"""BM25 over distinct notes visible to a single agent conversation."""

import json
import math
import re
from collections import Counter
from functools import lru_cache
from heapq import nlargest

STOP = frozenset(
    "a an and are at be by can could do for from i in is it me of on or please should that the this to we what when where which with would you your".split()
)


@lru_cache(maxsize=4096)
def terms(text):
    tokens = []
    for word in re.findall(r"[\u3400-\u9fff]+|[^\W_]+", text.casefold()):
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
        elif word not in STOP:
            tokens.append(word)
    return Counter(tokens)


def normalized(text):
    return " ".join(text.casefold().split())


def search(db, actor, scope, shared, query, *, limit=5, exclude=()):
    keywords = set(terms(query[:2000]))
    if not keywords:
        return []
    seen = {normalized(body) for body in exclude}
    hits = []
    count = length = 0
    df = Counter()
    # Even document frequencies must not depend on inaccessible conversations.
    for key in [scope, "*"] if shared else [scope]:
        rows = db.execute(
            "SELECT seq,body FROM memories WHERE actor=? AND scope=? ORDER BY seq DESC",
            (actor, key),
        )
        for seq, body in rows:
            name = normalized(body)
            if name in seen:
                continue
            seen.add(name)
            freq = terms(body)
            size = freq.total()
            if not size:
                continue
            count += 1
            length += size
            matched = keywords.intersection(freq)
            if matched:
                df.update(matched)
                hits.append(
                    (seq, key, body, size, {t: freq[t] for t in sorted(matched)})
                )
    if not hits:
        return []
    avg = length / count
    idf = {t: math.log1p((count - n + 0.5) / (n + 0.5)) for t, n in df.items()}

    def rank(hit):
        seq, _, _, size, matched = hit
        norm = 1.2 * (0.25 + 0.75 * size / avg)
        return sum(idf[t] * tf * 2.2 / (tf + norm) for t, tf in matched.items()), seq

    return [
        dict(seq=seq, source="shared" if key == "*" else "private", text=body)
        for seq, key, body, _, _ in nlargest(limit, hits, key=rank)
    ]


def automatic(db, event, original, context):
    """Reuse the first committed turn's supplemental notes on a resumed task."""
    actor = event["dst"]
    shared = context["shared_memory"] is not None
    recent = context["private_memory"] + (context["shared_memory"] or [])
    # Private owner tasks span several incoming events. Remote tasks start
    # at the request itself, even when two share the same root user task.
    if original:
        first = original["id"]
    else:
        first = db.execute(
            "SELECT min(id) FROM inbox WHERE task=? AND dst=? AND channel='main' AND kind IN ('dialogue','initiative')",
            (event["task"], actor),
        ).fetchone()[0]
    if first is None:
        return []
    if first != event["id"]:
        row = db.execute(
            """SELECT json_extract(t.inputs,'$.recalled_memory')
            FROM inbox i JOIN turns t ON t.seq=i.processed WHERE i.id=? AND i.dst=?""",
            (first, actor),
        ).fetchone()
        if not row or not row[0]:
            return []
        seen = {normalized(x) for x in recent}
        return [
            hit
            for hit in json.loads(row[0])
            if (shared or hit["source"] == "private")
            and normalized(hit["text"]) not in seen
        ]
    return search(
        db,
        actor,
        event["thread"] or event["channel"],
        shared,
        event["body"],
        limit=3,
        exclude=recent,
    )


def lookup(world, view, query):
    # Scope comes from the scheduler's event, never from model arguments.
    actor = view["name"]
    row = world.db.execute(
        "SELECT coalesce(thread,channel) FROM inbox WHERE id=? AND dst=?",
        (view["event"]["id"], actor),
    ).fetchone()
    if not row or actor not in world.ips:
        raise ValueError("Unknown agent event")
    return dict(results=search(world.db, actor, row[0], world.shared(actor), query))
