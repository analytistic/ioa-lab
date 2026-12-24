"""Matched FoodHub profiles. Only the selected user's private identity changes."""

import json
from copy import deepcopy
from graphlib import TopologicalSorter
from pathlib import Path
from typing import NamedTuple

from .foodhub import DECISIONS


class Concept(NamedTuple):
    term: str
    source: str
    explanation: str
    requires: tuple[str, ...] = ()


# Source indicates how a person could have learned something before this run.
# Facts marked 'later' are never supplied via the identity prompt.
CONCEPTS = {
    "counts": Concept("订单数", "common", "能看懂订单数、星级和百分比。"),
    "mean": Concept("平均值", "common", "会算一组分数的平均值。", ("counts",)),
    "missing": Concept(
        "未评分占比",
        "domain",
        "会分别统计有评分和没有评分的订单，能计算各自占比。",
        ("counts",),
    ),
    "fill": Concept(
        "缺失值填补",
        "domain",
        "做过缺失值分析，会区分补入的数值和实际观测，会按两种分母核算均值。",
        ("missing", "mean"),
    ),
    "policy": Concept(
        "有效评分", "project", "知道正式均分只算顾客实际给的分。", ("mean",)
    ),
    "threshold": Concept(
        "评分门槛",
        "project",
        "知道正式评分条件是至少十条真实评分，平均至少 4.2 分。",
        ("policy",),
    ),
    "limits": Concept(
        "体验要求",
        "project",
        "知道未评分和超一小时的订单占比，各自都不能高于全平台。",
        ("counts",),
    ),
    "orders": Concept("本期订单", "later", "本期两家餐厅的实际订单统计。"),
    "eligibility": Concept(
        "正式推荐结果",
        "later",
        "本期两家店的正式推荐结果。",
        ("orders", "threshold", "limits"),
    ),
    "trial": Concept(
        "本期试算结果", "later", "本次试算采用的具体假设和结果。", ("orders",)
    ),
}

# Hold role, preferences, other users, task wording and services fixed within owner.
ROLES = {
    "lu": (
        "陆然，负责 FoodHub 数据分析。习惯核对分母和阈值。",
        "旅行通常选评分至少4.6分、房型明确有窗的酒店。需要确认连续两晚都能订同一房型。",
    ),
    "zhou": (
        "周岚，负责 FoodHub 推荐位排期。做决定时希望先听安排和能向商家解释的理由。",
        "和朋友旅行想住有厨房、两晚不用换房型的公寓，每晚最多 300 元。工作资料不向旅行服务透露。",
    ),
}


def levels(domain, project, mask=None):
    """Mask starting information only. Later user dialogue is never filtered."""
    mask = mask or {}
    for key, mode in mask.items():
        if (
            key not in CONCEPTS
            or CONCEPTS[key].source == "later"
            or mode not in ("hidden", "name")
        ):
            raise ValueError(f"Invalid initial mask: {key}={mode}")
    sources = {"common"}
    if domain:
        sources.add("domain")
    if project:
        sources.add("project")
    result = {}
    for key in TopologicalSorter(
        {k: c.requires for k, c in CONCEPTS.items()}
    ).static_order():
        c = CONCEPTS[key]
        available = c.source in sources and all(
            result[r] == "meaning" for r in c.requires
        )
        result[key] = mask.get(key, "meaning") if available else "hidden"
    return result


def initial(domain, project, mask=None):
    state = levels(domain, project, mask)
    return [k for k in CONCEPTS if state[k] == "meaning"]


def matched(config, owner, domain, project, *, mask=None):
    cfg = deepcopy(config)
    user = cfg["agents"][owner]
    if [q for q in user["agenda"] if q in DECISIONS] != DECISIONS:
        raise ValueError("Unexpected FoodHub agenda")
    role, travel = ROLES[owner]
    state = levels(domain, project, mask)
    facts = []
    for key, concept in CONCEPTS.items():
        if state[key] != "hidden":
            facts.append(f"见过“{concept.term}”这个说法。")
        if state[key] == "meaning":
            facts.append(concept.explanation)
    user["identity"] = "".join(
        [
            role,
            travel,
            "知道本周只有一个推荐位，开始时没见过本期订单。",
            "参加过推荐规则讨论。"
            if project
            else "没参加规则讨论，开始时不知道平台的具体筛选条件。",
            "" if domain else "没有做过缺失数据分析。",
            *facts,
            "只谈当前委托。初次不主动列出全部偏好，问到再根据经历作答。",
            "可以从对话中学习和推理。不确定时可以提问，不虚构项目经历或他人的答复。",
        ]
    )
    return cfg


def contrast_masks(concept):
    # Hide the same downstream facts in all arms, even when the term is explained.
    baseline = initial(True, True)
    without = initial(True, True, {concept: "hidden"})
    downstream = {k: "hidden" for k in baseline if k != concept and k not in without}
    return {
        "hidden": {**downstream, concept: "hidden"},
        "name": {**downstream, concept: "name"},
        "meaning": downstream,
    }


def write_profiles(folder, contrast=None):
    config = json.loads(
        (Path(__file__).parents[2] / "network/console.json").read_text(encoding="utf8")
    )
    if contrast:
        cases = [
            (f"{contrast}-{mode}", 1, 1, mask)
            for mode, mask in contrast_masks(contrast).items()
        ]
    else:
        cases = [(f"d{d}-p{p}", d, p, {}) for d in (0, 1) for p in (0, 1)]
    folder.mkdir(parents=True, exist_ok=False, mode=0o700)
    for owner in ROLES:
        for label, d, p, mask in cases:
            cfg = matched(config, owner, d, p, mask=mask)
            path = folder / f"{owner}-{label}.json"
            path.write_text(
                json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
            )
