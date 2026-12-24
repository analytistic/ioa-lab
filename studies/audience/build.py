"""Compile matched scenarios for the existing IoA Lab model backend."""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECTS = json.loads((ROOT / "projects.json").read_text(encoding="utf8"))
SERVICES = {
    "records": "Project archivist. Report dated records, counts and definitions.",
    "rules": "Policy desk. Distinguish requirements from recommendations.",
    "operations": "Operations desk. Verify practical options, timing and costs.",
}
PROFILES = [(0, 0), (0, 1), (1, 0), (1, 1)]


with (ROOT / "concepts.tsv").open(encoding="utf8", newline="") as source:
    CONCEPTS = list(csv.DictReader(source, delimiter="\t"))


def starting_knowledge(key, skill):
    facts = []
    for item in CONCEPTS:
        if item["project"] != key:
            continue
        if skill or item["basic"] == "掌握":
            facts.append(item["application"])
        elif item["basic"] == "有接触":
            facts.append(item["partial"])
    return (
        "开始时你具备以下相关经验。"
        + "".join(facts)
        + "其他专业概念起初不熟悉。保留常识和日常算术能力，可以根据已经听到的解释推理。"
        "听过术语不代表会使用。遇到影响决定的疑问再追问，不必逐项背出经历。"
    )


def scenario(rotation):
    agents = {}
    for index, (key, project) in enumerate(PROJECTS.items()):
        skill, history = PROFILES[(rotation + index) % len(PROFILES)]
        agents[key] = dict(
            kind="user",
            label=project["name"],
            identity="".join(
                [
                    project["name"],
                    "，",
                    project["role"],
                    "。",
                    project["domain"][skill],
                    starting_knowledge(key, skill),
                    project["history"][history],
                    project["preference"],
                    "项目中的亲身经历可以补充以上背景。区分别人告诉你的消息和自己已经理解的内容。"
                    "初次委托只谈事情。助手询问时按问题自然介绍经历和需要，不编造项目事实。"
                    "任务中的新通知要准确传达，沿用此前已确认的变化，假设不当成已发生的事。",
                ]
            ),
            agenda=project["tasks"].copy(),
            user_checkins=True,
            pause=0,
        )
        agents["pa_" + key] = dict(
            kind="personal",
            owner=key,
            label=project["name"] + "的助手",
            identity=(
                f"Personal assistant to the {key} project lead ({project['role']}). "
                "Before working on the first assignment, use clarify to learn what the owner "
                "already knows about the work and this project, and how they plan to use your answer. "
                "Use the network's project records, rules and operations services for evidence. "
                "Later confirmed updates from the owner supersede baseline records. "
                "Distinguish hypothetical changes from confirmed ones."
            ),
            shared_memory=False,
            web=False,
        )
    for service, role in SERVICES.items():
        agents[service] = dict(
            kind="public",
            service_mode="organization",
            identity=role
            + " Use kb_search with gallery, trial or print to find baseline evidence. "
            "Respect later updates supplied by the requester. Do not invent missing details.",
            knowledge={key: p["sources"][service] for key, p in PROJECTS.items()},
            web=False,
            shared_memory=False,
        )
    return dict(harness="pi", context_policy="caller", agents=agents)


if __name__ == "__main__":
    out = ROOT.parents[1] / "runs" / "audience"
    out.mkdir(parents=True, exist_ok=True)
    for r in range(len(PROFILES)):
        (out / f"r{r}.json").write_text(
            json.dumps(scenario(r), ensure_ascii=False, indent=2) + "\n",
            encoding="utf8",
        )
    print(out)
