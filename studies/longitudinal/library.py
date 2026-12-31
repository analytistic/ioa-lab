"""Read one public agent's dated references. No scoring data, identities or routing."""

import json
import re
from contextlib import closing
from functools import lru_cache

from network.recall import terms

COLUMNS = {
    "retail": "day market invoice sku units pence",
    "pay": "day interaction scheme device merchant eur_cents refused credit foreign_ip",
    "nli": "day corpus original runner_up entailment neutral contradiction item",
    "emotion": "day parent raters unclear multilabel votes distinct_labels",
    "pkg": "day package version first prerelease files bytes tags patch wheels",
    "rate": "day rate date bp p01 p25 p75 p99",
    "curve": "day date yield_bp",
    "fx": "day date per_eur",
}


def search_tokens(text):
    # Match English words and Chinese character pairs in the same index.
    return " ".join(terms(text).elements())


class Library:
    def __init__(self, stack, digest, graph):
        from .publisher import open_bank

        self.db = stack.enter_context(closing(open_bank(digest)))
        if self.db.execute("SELECT digest FROM graph").fetchone() != (graph,):
            raise ValueError("Mismatched reference library")
        self.grants = {
            name: (shelf, json.loads(streams))
            for name, shelf, streams in self.db.execute("SELECT * FROM grants")
        }
        self.catalog = lru_cache(maxsize=90)(self._catalog)
        stack.callback(self.catalog.cache_clear)

    def _catalog(self, shelf, day):
        return [
            {"document": doc, "title": title}
            for doc, title in self.db.execute(
                "SELECT doc,title FROM documents WHERE shelf=? AND day<=? ORDER BY day DESC,doc",
                (shelf, day),
            )
        ]

    def describe(self, name, day):
        _, streams = self.grants[name]
        text = (
            f"Day {day}. Search local released documents by English or Chinese keywords. "
            "Use 'catalog' to list documents, doc:line to read a passage, or an exact batch ID for a local case record."
        )
        if streams:
            text += (
                " Data series: "
                + ", ".join(streams)
                + ". Use series:row for a 1-based row or just the series name for recent rows."
            )
        return text

    def search(self, name, day, query):
        shelf, streams = self.grants[name]
        text = query.strip().lower()[:300]
        if text == "catalog":
            return {"results": self.catalog(shelf, day), "series": streams}
        key, separator, pos = text.partition(":")
        if key in COLUMNS:
            if key not in streams or (
                separator and not re.fullmatch(r"[0-9]{1,9}", pos)
            ):
                return {"results": []}
            if separator:
                rows = self.db.execute(
                    "SELECT n,body FROM observations WHERE series=? AND n=? AND day<=?",
                    (key, int(pos), day),
                )
            else:
                rows = self.db.execute(
                    "SELECT n,body FROM observations WHERE series=? AND day<=? ORDER BY day DESC,n DESC LIMIT 4",
                    (key, day),
                )
            return {
                "results": [
                    {
                        "document": key,
                        "line": n,
                        "values": dict(
                            zip(COLUMNS[key].split(), json.loads(body), strict=True)
                        ),
                    }
                    for n, body in rows
                ]
            }
        if separator and re.fullmatch(r"[0-9]{1,9}", pos):
            rows = self.db.execute(
                "SELECT doc,n,day,body FROM passages WHERE shelf=? AND doc=? AND n=? AND day<=?",
                (shelf, key, int(pos), day),
            )
        else:
            tokens = list(terms(text))[:24]
            if not tokens:
                return {"results": []}
            # Only generated word tokens reach the FTS query language.
            phrase = " OR ".join(f'"{t}"' for t in tokens)
            rows = self.db.execute(
                """SELECT p.doc,p.n,p.day,p.body FROM lookup
                   JOIN passages p ON p.rowid=lookup.rowid
                   WHERE lookup MATCH ? AND p.shelf=? AND p.day<=?
                   ORDER BY (p.zh=? OR p.en=?) DESC,bm25(lookup, 4, 1),p.rowid LIMIT 4""",
                (phrase, shelf, day, text, text),
            )
        return {
            "results": [
                {"document": doc, "line": n, "published": start, "text": body}
                for doc, n, start, body in rows
            ]
        }
