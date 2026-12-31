"""Offline owner evidence and opt-in preparation of paired, role-private histories."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from . import owners

LEVELS = ("none", "name", "meaning", "example")


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def prior(job, level):
    if level not in LEVELS:
        raise ValueError("Unknown exposure condition")
    if level == "none":
        return ""
    term = job["term"]
    if level == "name":
        return f"以前只听人提过“{term}”这个说法，没听过解释"
    text = f"以前看过一段关于“{term}”的说明。" + job["meaning"]
    if level == "example":
        text += "当时用过这个例子。" + job["example"]
    return text.rstrip("。")


class OwnerGraph:
    def __init__(self, directory):
        path = Path(directory)
        self.graph = json.loads((path / "v2/graph.json").read_text())
        data = json.loads((path / "v2/evidence.json").read_text())
        meta = data["meta"]
        if (
            meta["version"] != 2
            or _hash((path / "v1.json").read_bytes()) != meta["v1"]
            or _hash(
                json.dumps(self.graph, ensure_ascii=False, sort_keys=True).encode()
            )
            != meta["graph"]
        ):
            raise ValueError("Owner evidence version mismatch")
        self.people = {p["id"]: p for p in owners.load(path / "v1.json")}
        self.answers = data["answers"]
        if self.answers.keys() != self.people.keys():
            raise ValueError("Missing or extra owners")
        for uid, answers in self.answers.items():
            person = self.people[uid]
            if any(
                self.graph["items"][item]["source"] != person["source"]
                or result not in ("+", "-", "?")
                for item, result in answers.items()
            ):
                raise ValueError("Invalid evidence or cross-source join")
            if person["domain"] == "B":
                ids = [next(iter(answers))[0] + str(i) for i in (7, 8, 23)]
            elif person["domain"] == "R":
                ids = owners.SOURCES["R"]["items"]
            else:
                ids = ["QID46", "QID47", "QID37", "QID39", "QID40"]
            if "".join(answers.get(k, ".") for k in ids) != person["pattern"]:
                raise ValueError("Historical evidence changed")

    def observations(self, uid):
        records = defaultdict(dict)
        for item, status in self.answers[uid].items():
            key = self.graph["items"][item]["node"]
            records[key][item] = status
        return dict(records)

    def context(self, uid, topic):
        job = self.graph["jobs"][topic]
        if self.people[uid]["domain"] != job["domain"]:
            raise ValueError("Task outside owner's field")
        keys = []

        def visit(key):
            if key in keys:
                return
            keys.append(key)
            for parent in self.graph["nodes"][key]["needs"]:
                visit(parent)

        for key in job["needs"]:
            visit(key)
        obs = self.observations(uid)
        return {k: obs.get(k, {}) for k in keys}

    def prepare(self, uid, orders, *, exposure=None):
        """Orders contain only a topic ID and private goal. No scoring file or rule version.

        Returns the study persona for owners.knowledge_at and independent agent configs.
        The preparation is fixed BEFORE the first task. Never include future materials.
        """
        person = self.people[uid]
        orders = list(orders)
        jobs = []
        extras = {}
        topics = set()
        legacy = owners.evidence(person)
        known = {r["item"] for records in legacy.values() for r in records}
        # Old exercise labels are already rendered by owners.render.
        old = {"QID" + x[1:] if x.startswith("Q") else x for x in known}
        if person["domain"] == "B":
            old = {form + str(i) for form in ("M", "N") for i in (7, 8, 23)}
        for topic, goal in orders:
            job = self.graph["jobs"][topic]
            topics.add(topic)
            jobs.append(
                {"domain": job["domain"], "goal": goal, "concepts": job["legacy"]}
            )
            for key, scores in self.context(uid, topic).items():
                outcomes = [
                    owners.OUTCOMES[code]
                    for item, code in scores.items()
                    if item not in old
                ]
                if outcomes:
                    label = self.graph["nodes"][key]["label"]
                    extras[key] = (
                        "之前做过“" + label + "”练习，记录为" + "、".join(outcomes)
                    )
        if exposure is not None:
            topic, level = exposure
            if topic not in topics:
                raise ValueError("Exposure unrelated to the agenda")
            extra = prior(self.graph["jobs"][topic], level)
            if extra:
                extras["prior"] = extra
        prepared = dict(person, past="。".join([person["past"], *extras.values()]))
        nodes = owners.agents(prepared, jobs)
        nodes[uid]["owner_study"].update(
            exposure=exposure, topics=[topic for topic, _ in orders]
        )
        return prepared, nodes

    def snapshot(self, world, uid, through=None):
        """Keep tested items, assigned reading, delivered messages and self-reports apart."""
        agent = world.agents[uid]
        cfg = agent["owner_study"]
        orders = list(zip(cfg["topics"], agent["agenda"], strict=True))
        person, _ = self.prepare(uid, orders, exposure=cfg.get("exposure"))
        log = owners.knowledge_at(world, person, through=through)
        topics = {f"{uid}-{n:06d}": topic for n, topic in enumerate(cfg["topics"], 1)}
        event_log = [
            {**event, "topic": topics[event["task"]]} for event in log["timeline"]
        ]
        return {
            "uid": uid,
            "tested": self.observations(uid),
            "exposure": cfg.get("exposure"),
            "timeline": event_log,
        }
