"""Release scheduled IoA work and local archives on a single experiment clock."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from functools import lru_cache

from network import knowledge_clock

from .build import ROOT
from .delivery import cache_input
from .monitor import StudyMonitor

BANKS = ROOT / "runs/sources/chronological"
TICKET = re.compile(r"[BRF][0-9]{3}T[0-9]{2}")


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def open_bank(digest):
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid task bank digest")
    path = BANKS / (digest + ".sqlite")
    if path.is_symlink() or fingerprint(path) != digest:
        raise ValueError("Execution bank changed")
    return sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)


class Publisher:
    def __init__(self, w, stack):
        cfg = w.config["study"]["calendar"]
        self.db = w.db
        self.cases = w.config["study"]["cases"]
        self.unique_tasks = len({item["ticket"] for item in self.cases.values()})
        self.first = cfg["first_day"]
        self.last = cfg["last_day"]
        self.day_ms = cfg["day_ms"]
        self.graph = cfg["graph"]
        self.bank = stack.enter_context(closing(open_bank(cfg["bank"])))
        self.library = None
        if "library" in cfg:
            from .library import Library

            self.library = Library(stack, cfg["library"], self.graph)
            if set(self.library.grants) != {
                name for name, node in w.agents.items() if node["kind"] == "public"
            }:
                raise ValueError("Reference library does not match the public network")
        self.remote_payments = frozenset(cfg.get("remote_payments", ()))
        self.network_inputs = cfg.get("network_inputs", False)
        if type(self.network_inputs) is not bool or (
            self.network_inputs and self.remote_payments
        ):
            raise ValueError("Choose one input delivery mode")
        if (self.network_inputs or self.remote_payments) and not self.library:
            raise ValueError("File exports need the dated library")
        self.monitor = StudyMonitor() if self.network_inputs else None
        self.institutions = {
            name
            for name, node in w.agents.items()
            if node["kind"] == "public" and node.get("service_mode") != "individual"
        }
        self.documents = (
            {
                doc: (shelf, day)
                for doc, shelf, day in self.library.db.execute(
                    "SELECT doc,shelf,day FROM documents"
                )
            }
            if self.network_inputs
            else {}
        )
        self.assignment = lru_cache(maxsize=512)(self._assignment)
        stack.callback(self.assignment.cache_clear)
        self.packet = lru_cache(maxsize=512)(self._read)
        stack.callback(self.packet.cache_clear)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS study_time(id INTEGER PRIMARY KEY CHECK(id=1),elapsed_ms INTEGER);
            INSERT OR IGNORE INTO study_time VALUES(1,0);
            CREATE TABLE IF NOT EXISTS study_dispatch(
                task TEXT PRIMARY KEY,ticket TEXT NOT NULL,scheduled_ms INTEGER,
                opened_ms INTEGER,opened_day INTEGER);
        """)
        self.resume()

    def resume(self):
        self.base = self.elapsed = self.db.execute(
            "SELECT elapsed_ms FROM study_time WHERE id=1"
        ).fetchone()[0]
        self.anchor = None
        current = knowledge_clock.current(self.db)
        self.day = current["day"] if current else 0

    def advance(self):
        """Only called by the running scheduler. A stopped runner accrues no time."""
        now = time.monotonic_ns()
        if self.anchor is None:
            self.anchor = now
        elapsed = self.base + (now - self.anchor) // 1_000_000
        day = min(self.last, self.first + elapsed // self.day_ms)
        if day != self.day:
            knowledge_clock.publish(self.db, self.graph, day)
            self.day = day
        if elapsed != self.elapsed:
            self.db.execute("UPDATE study_time SET elapsed_ms=? WHERE id=1", (elapsed,))
            self.elapsed = elapsed

    def _read(self, ticket):
        row = self.bank.execute(
            "SELECT day,packet FROM schedule JOIN packets USING(ticket) WHERE ticket=?",
            (ticket,),
        ).fetchone()
        if row is None:
            return None
        return row[0], json.loads(row[1])

    def remote(self, ticket):
        return ticket in self.remote_payments or self.network_inputs

    def _assignment(self, ticket):
        from .batch_export import assignment

        day, _ = self.packet(ticket)
        manifest = self.bank.execute(
            "SELECT trial FROM packets WHERE ticket=?", (ticket,)
        ).fetchone()[0]
        return assignment(ticket, day, manifest)

    def request(self, task, ticket):
        """A busy user keeps the oldest due entry until World can open it."""
        item = self.cases[task]
        if ticket != item["ticket"]:
            raise ValueError("Agenda does not match assignment")
        if item["due_ms"] > self.elapsed:
            return None
        day, packet = self.packet(ticket)
        if day != item["day"] or day > self.day:
            raise ValueError("Invalid release day")
        if not self.remote(ticket):
            reading, trial = self.bank.execute(
                "SELECT reading,trial FROM packets WHERE ticket=?", (ticket,)
            ).fetchone()
            for name, data in (("reading.md", reading), ("trial.csv", trial)):
                cache_input(packet["case"]["inputs"][name], data.encode())
        self.db.execute(
            "INSERT INTO study_dispatch VALUES(?,?,?,?,?)",
            (task, ticket, item["due_ms"], self.elapsed, self.day),
        )
        return packet["goal"]

    def agenda(self, owner, plan, position):
        """Monitor-only labels. Reading them never changes the date."""
        rows = []
        for i, ticket in enumerate(plan, 1):
            item = self.cases[f"{owner}-{i:06d}"]
            suffix = ""
            if i > position:
                suffix = (
                    " · 待办"
                    if self.day and item["due_ms"] <= self.elapsed
                    else " · 未到期"
                )
            rows.append(f"第 {item['day']} 天 · {ticket}{suffix}")
        return rows

    def case(self, task):
        item = self.cases.get(task)
        if item and item["due_ms"] <= self.elapsed and item["day"] <= self.day:
            case = self.packet(item["ticket"])[1]["case"]
            if self.network_inputs:
                return dict(case, inputs={}, assignment=self.assignment(item["ticket"]))
            if item["ticket"] in self.remote_payments:
                return dict(
                    case,
                    inputs={},
                    assignment=(
                        f"Day {item['day']}. Obtain the original transaction CSV and review brief for {item['ticket']} "
                        "from the network by requesting files. No inputs have been supplied locally. "
                        "Obtain the approved rules, closed counts and handling times for all checks. "
                        "Read received_files in your workspace. Do not guess missing figures."
                    ),
                )
            return case
        return {}

    def lookup(self, name, query):
        if self.library and not TICKET.fullmatch(query.strip().upper()):
            return self.library.search(name, self.day, query)
        line = self.record(name, query)
        return {
            "results": [{"document": "local archive", "line": 1, "text": line}]
            if line
            else []
        }

    def record(self, name, query):
        # Check the caller's requested batch, never the hidden root task ID.
        ticket = query.strip().upper()
        if TICKET.fullmatch(ticket):
            row = self.packet(ticket)
            if row and row[0] <= self.day:
                return row[1]["case"]["public_records"].get(name)
        return None
