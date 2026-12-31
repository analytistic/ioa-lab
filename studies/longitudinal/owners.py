"""Offline, opt-in owner cohorts. No runtime access to individual survey files."""

import argparse
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

DATA = Path(__file__).with_name("owner_patterns.json").read_bytes()
BANK = json.loads(DATA)
GRAPH = BANK["graph"]
SOURCES = BANK["sources"]
DOMAINS = {"B": "商业运营与数据分析", "R": "科学研究与编程", "F": "政策与金融研究"}
# Role, ordinary responsibility, private experience. These are fictional scenarios.
ROLES = {
    "B": [
        (
            "区域运营专员",
            "每周要向店长说明哪些门店适合参与推广",
            "上次两家店都想参加活动，我负责收集店长的异议",
        ),
        (
            "渠道分析助理",
            "负责把不同渠道的经营数据整理成周报",
            "上季度渠道改过名字，我曾逐一找同事确认报表里对应哪一列",
        ),
        (
            "商户运营主管",
            "负责商户名单和下一轮活动预算",
            "以前只负责一家店，这个月开始汇总几个城市的意见",
        ),
    ],
    "R": [
        (
            "课题组研究助理",
            "负责整理复标结果和安排下一批复核",
            "我接手了往届同学的实验记录，原作者已经离组",
        ),
        (
            "数据标注项目协调员",
            "负责向标注团队解释哪些样本需要复审",
            "上一次评审两位同事意见不同，我把各自的理由整理给了组长",
        ),
        (
            "实验室研究生",
            "负责复现实验并在组会上汇报",
            "之前用的是师兄整理好的表，这次需要从原始文件重新核对",
        ),
    ],
    "F": [
        (
            "行业研究助理",
            "负责整理政策变化对行业项目的影响",
            "上个月有一份公告发过更正稿，我负责把两个版本归档",
        ),
        (
            "财经栏目编辑",
            "负责核查市场快讯和政策解读中的说法",
            "上次稿件被退回后，我一直保留原文和修改记录",
        ),
        (
            "企业政策联络员",
            "负责向分支机构说明政策适用范围和申报安排",
            "之前是总部统一报送，这次轮到我收集各分支的情况",
        ),
    ],
}
EXPERIENCES = {
    "B": (
        "我被临时叫去给没有参加前期会议的店长讲过一次结果",
        "我上次照着总表交了名单，有商户想知道自己为什么没被选上",
        "两份周报曾给出不同结论，我后来一直保留原始表格",
        "我一般要等一线同事回复后才能确认哪些记录有改动",
        "上次的表是我和财务各做一半，合并时漏掉了一家店",
        "我曾代同事处理商户申诉，遇到过只有截图没有原表的情况",
    ),
    "R": (
        "我上次只交了最终表格，组会上有人想知道换一批样本还能不能复现",
        "汇报对象里有刚加入项目的同学，我负责回答他们的追问",
        "我曾把同名文件的两个版本弄混过，后来给文件加了日期",
        "之前的实验有人帮我整理数据，这次我要自己决定怎样安排复核",
        "我负责过一次跨组交接，双方给同一批样本取了不同名字",
        "我曾把审稿意见整理成逐条核验的小表，交给同学们分工",
    ),
    "F": (
        "上次开会时，外地同事专门来问他们的情况是否也适用",
        "我曾收到过两份说法不同的简报，后来找到了原文件",
        "上次我引用的图没有标时间，会上有人要求我会后补充",
        "我需要把同一份材料分别讲给部门负责人和一线同事听",
        "工作中我经常收到转发的政策截图，之前有一次只截到了正文的一半",
        "我曾经根据一份征求意见稿准备材料，后来正式文件改动很大",
    ),
}
PREFERENCES = (
    "平时喜欢先听结论，再看依据",
    "喜欢拿一个例子和手边的情况对一对",
    "希望知道哪一步需要自己决定",
    "喜欢用短清单核对",
    "习惯先问这次和上次有什么不同",
)
# Evidence refers to a particular attempt. Do not show the graph or a worked answer.
EXERCISES = {
    "B": (
        "读出一组数据的基本占比",
        "比较不同规模的两组实际人数",
        "合并人数不同的两组平均数",
    ),
    "R": ("用 Python 筛选正数", "用 Python 按词计数", "用 Python 读取文件求均值"),
    "F": (
        "把每百人的发生数换成百分比",
        "把千分之一写成百分数",
        "判断通胀后的购买力",
        "判断股票基金的本金风险",
        "判断分散投资的风险",
    ),
}
OUTCOMES = {"+": "答对", "-": "未答对", "?": "当时选了不知道", ".": "无作答记录"}

# Only explicitly requested variants receive these synthetic, historical examples.
LESSONS = {
    "B04": (
        "缺失评分与分母",
        "上次有十份回访，六人打分，三人给好评。按打分者算是五成，按所有回访算是三成。",
    ),
    "R05": (
        "相对多数和过半",
        "有次投票是四票、三票、两票。第一项票数最多，却没有超过总票数的一半。",
    ),
    "F12": (
        "发布日期和生效日",
        "旧项目在四月发布通知，明确从六月起按新办法办理。五月办理的事项仍用旧办法。",
    ),
}
# Small smoke-test goals only. No grading keys or future releases belong here.
EXAMPLES = {
    "B": (
        "B04",
        "准备下周商户活动，想让助手帮我核对回访数据。先和我确认需要哪些材料和判断标准。",
    ),
    "R": (
        "R05",
        "组里要整理新一批复标结果。我想请助手帮我复核，先谈谈还要准备哪些材料。",
    ),
    "F": (
        "F12",
        "我要为下周例会梳理新通知影响的项目。先请助手和我确认应该收集哪些日期和文件。",
    ),
}
FAMILY = "林周许陆孙邵方陈李罗余江赵顾苏吴杨郑王曹唐何谢高夏韩刘沈钟齐"
GIVEN = (
    "清",
    "佳慧",
    "俊成",
    "岚",
    "泽宇",
    "小满",
    "叶舟",
    "昕悦",
    "然",
    "明轩",
    "舒宁",
    "思远",
    "晴",
    "云帆",
    "溪",
    "子萱",
    "晓宇",
    "以安",
    "卓",
    "青禾",
    "锦",
    "昕",
    "若航",
    "航",
    "晓月",
    "南",
    "辰",
    "嘉言",
    "一鸣",
    "可欣",
    "安",
    "明",
    "彦",
    "新雨",
    "嘉",
    "晓",
    "欣",
    "悦",
    "扬",
    "星",
)


def cohort(size=300, seed=731228):
    """Independently permute each source's response vectors, never their columns."""
    if not 1 <= size <= len(FAMILY) * len(GIVEN):
        raise ValueError("Unsupported cohort size")
    names = [family + given for given in GIVEN for family in FAMILY]
    random.Random(f"{seed}/names").shuffle(names)
    decks = defaultdict(list)
    biographies = defaultdict(list)
    result = []
    for i in range(size):
        d = tuple(DOMAINS)[i % 3]
        source = SOURCES[d]
        if not decks[d]:
            deck = list(Counter(source["counts"]).elements())
            if len(deck) != source["n"]:
                raise ValueError("Source count mismatch")
            random.Random(f"{seed}/evidence/{d}/{i}").shuffle(deck)
            decks[d] = deck
        pattern = decks[d].pop()
        role, duty, past = ROLES[d][i // 3 % len(ROLES[d])]
        # Balance fictional context independently of the selected test pattern.
        if not biographies[role]:
            pairs = [(x, y) for x in (past, *EXPERIENCES[d]) for y in PREFERENCES]
            random.Random(f"{seed}/bio/{role}/{i}").shuffle(pairs)
            biographies[role] = pairs
        past, preference = biographies[role].pop()
        result.append(
            {
                "id": f"u{i:03d}",
                "name": names[i],
                "domain": d,
                "role": role,
                "duty": duty,
                "past": past,
                "preference": preference,
                "pattern": pattern,
                "source": source["name"],
            }
        )
    return result


def evidence(person):
    d, code = person["domain"], person["pattern"]
    source = SOURCES[d]
    if source["name"] != person["source"] or code not in source["counts"]:
        raise ValueError("Unobserved combination or wrong source")
    result = defaultdict(list)
    for key, item, title, outcome in zip(
        source["nodes"], source["items"], EXERCISES[d], code, strict=True
    ):
        if outcome != ".":
            result[key].append(
                {"item": item, "topic": title, "result": OUTCOMES[outcome]}
            )
    return dict(result)


def relevant(keys):
    """Prerequisites select evidence to inspect. They never create evidence."""
    keep = set()

    def add(k):
        if k in keep:
            return
        if k not in GRAPH:
            raise ValueError(f"Unknown concept {k}")
        keep.add(k)
        for prerequisite in GRAPH[k]["uses"]:
            add(prerequisite)

    for key in keys:
        add(key)
    return [k for k in GRAPH if k in keep]


def render(person, *, lesson=None):
    """Render just the owner prompt. Never send IDs, missing skills or the answer key."""
    history = defaultdict(list)
    for records in evidence(person).values():
        for r in records:
            result = r["result"]
            if person["domain"] == "R":
                result = {"答对": "首次提交通过", "未答对": "首次提交没通过"}[result]
            history[result].append(r["topic"])
    summary = "过去练习时，" + "，".join(
        "、".join("“" + t + "”" for t in titles)
        + ("这道题" if len(titles) == 1 else "这几道题都")
        + result
        for result, titles in history.items()
    )
    parts = [
        person["name"] + "，" + person["role"] + "，" + person["duty"],
        person["past"],
        person["preference"],
        summary,
    ]
    if lesson is not None:
        key, level = lesson
        if (
            key not in LESSONS
            or key[0] != person["domain"]
            or level not in ("none", "name", "example")
        ):
            raise ValueError("Invalid exposure")
        title, example = LESSONS[key]
        if level == "name":
            parts.append("过去只听过“" + title + "”这个名称，没看过具体解释")
        if level == "example":
            parts.append(
                "过去读过一个关于“" + title + "”的例子。" + example.rstrip("。")
            )
    parts.append(
        "这些经历只代表当时的情况。可以根据新材料推理和改正。不要凭职业编造经历或假定已读过本期文件。只听过的说法不必装懂，有疑问可以具体追问"
    )
    return "。".join(parts) + "。"


def agents(person, jobs, *, lesson=None):
    """Create independent node configs for one owner and assistant, for either arm.

    Jobs provide domain (commission), goal and concepts. A cross-domain dependency
    is fine. Check commission fit without filtering on an owner's test results.
    """
    agenda, topics = [], []
    for job in jobs:
        if job["domain"] != person["domain"] or not job["goal"].strip():
            raise ValueError("Invalid commission for this owner")
        topics.append(relevant(job["concepts"]))
        agenda.append(job["goal"])
    if not agenda:
        raise ValueError("Missing owner agenda")
    uid, name = person["id"], person["name"]
    return {
        uid: {
            "kind": "user",
            "label": name,
            "identity": render(person, lesson=lesson),
            "user_checkins": False,
            "user_journal": True,
            "agenda": agenda,
            "pause": 0,
            "owner_study": {"concepts": topics, "lesson": lesson},
        },
        "pa_" + uid: {
            "kind": "personal",
            "label": name + "的助手",
            "owner": uid,
            "shared_memory": True,
            "card_description": "Personal assistant.",
            "identity": f"Personal assistant. Your owner is {name}，{person['role']}。"
            "Clarify the owner's needs and relevant experience in conversation. "
            "Do not infer knowledge from occupation. No real-world commitments.",
        },
    }


def knowledge_at(world, person, *, through=None, focus=None):
    """Researcher's view only. Link a note to the task, never infer mastery from text."""
    uid = person["id"]
    node = world.agents[uid]
    study = node["owner_study"]
    if render(person, lesson=study["lesson"]) != node["identity"]:
        raise ValueError("Wrong profile for this world")
    start = evidence(person)
    nodes = {
        k: {"initial": start.get(k, []), "material": "none", "events": []}
        for k in (GRAPH if focus is None else relevant(focus))
    }
    if study["lesson"]:
        key, level = study["lesson"]
        if key in nodes:
            nodes[key]["material"] = level
    topics = {f"{uid}-{n:06d}": keys for n, keys in enumerate(study["concepts"], 1)}
    # Timestamp by committed user turn. Ignore queued messages, assistant-only
    # conversations, future notes and the owner's other agent consultations.
    events = []
    for seq, task, kind, body, note in world.db.execute(
        """SELECT i.processed,i.task,i.kind,i.body,m.body FROM inbox i
           LEFT JOIN memories m ON m.actor=i.dst AND m.seq=i.processed AND m.scope='main'
           WHERE i.dst=? AND i.processed IS NOT NULL AND i.channel='main'
           AND (? IS NULL OR i.processed<=?) ORDER BY i.processed""",
        (uid, through, through),
    ):
        if task not in topics:
            continue
        if kind in ("dialogue", "clarify"):
            events.append({"seq": seq, "task": task, "kind": "收到消息", "text": body})
        if note:
            match = re.match(r"【(听过|疑问|尝试|更正)】", note)
            events.append(
                {
                    "seq": seq,
                    "task": task,
                    "kind": match[1] if match else "自记",
                    "text": note,
                }
            )
    for event in events:
        # Index only explicit mentions, not every concept associated with the task.
        for key in topics[event["task"]]:
            if key not in nodes:
                continue
            names = [GRAPH[key]["label"], *ALIASES.get(key, ())]
            if any(term in event["text"] for term in names):
                nodes[key]["events"].append(
                    {"seq": event["seq"], "kind": event["kind"]}
                )
    return {"owner": uid, "nodes": nodes, "timeline": events}


ALIASES = {
    "B01": ("百分比", "百分数"),
    "B02": ("基数",),
    "B03": ("加权平均", "加权均值"),
    "B04": ("未评分", "未打分", "没打分", "缺失评分"),
    "B05": ("滚动窗口",),
    "B06": ("辛普森悖论",),
    "B09": ("去重",),
    "R03": ("因果",),
    "R05": ("相对多数", "过半", "票数最多"),
    "R06": ("得票率", "领先票差"),
    "R07": ("信息熵", "异众比率"),
    "F01": ("通胀", "购买力"),
    "F03": ("分散投资",),
    "F04": ("债券价格",),
    "F05": ("复利",),
    "F12": ("发布日期", "生效日", "追溯"),
}


def load(path):
    """Reject a changed graph or mismatched cohort before reusing a paired study."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        data["version"] != 1
        or data["source_sha256"] != hashlib.sha256(DATA).hexdigest()
        or data["domains"] != DOMAINS
        or data["graph"] != GRAPH
    ):
        raise ValueError("Owner source or graph changed")
    expected = cohort(len(data["users"]), data["seed"])
    for record, p in zip(data["users"], expected, strict=True):
        if record != dict(p, evidence=evidence(p)):
            raise ValueError("Inconsistent owner record")
    return expected


def sample_config(people):
    """Minimal paired nodes for testing requests. Public services are added by the study."""
    nodes = {}
    for p in people:
        d = p["domain"]
        key, goal = EXAMPLES[d]
        pair = agents(p, [{"domain": d, "concepts": [key], "goal": goal}])
        if nodes.keys() & pair.keys():
            raise ValueError("Duplicate owner ID")
        nodes.update(pair)
    return {
        "harness": "pi",
        "agents": nodes,
        "personal_contacts": {},
        "preload_organizations": False,
        "context_policy": "caller",
    }


def save(path, size=300, seed=731228):
    people = cohort(size, seed)
    output = {
        "version": 1,
        "seed": seed,
        "source_sha256": hashlib.sha256(DATA).hexdigest(),
        "domains": DOMAINS,
        "graph": GRAPH,
        "users": [dict(p, evidence=evidence(p)) for p in people],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(path, len(people), dict(Counter(p["domain"] for p in people)))
    return people


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--size", type=int, default=300)
    parser.add_argument("--seed", type=int, default=731228)
    args = parser.parse_args()
    save(args.path, args.size, args.seed)
