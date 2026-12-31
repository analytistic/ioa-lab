"""Paired service trajectories. All proposals, releases and private follow-ups are synthetic."""

import hashlib
import json
import random
import re
from pathlib import Path

from . import editorial

ROOT = Path(__file__).resolve().parents[2]
FIELD = json.loads((ROOT / "network/field_data.json").read_text())
SEED = 731228
STEPS = 25
CHECKPOINTS = [0, 5, 10, 15, 20, 25]
TITLES = [
    (
        "人机研究",
        "HRI",
        "机器人求助语复验",
        "比较主观感知与操作完成率，核实本轮预注册的主要终点",
    ),
    (
        "证据评审",
        "Evidence",
        "科学问答样本复评",
        "研究正文、图表和跨论文证据，核实本轮纳入标准",
    ),
    (
        "推荐研究",
        "Diversity",
        "推荐策略验收",
        "区分列表内多样性和全站覆盖，核实试点指标",
    ),
    ("餐饮评估", "Food", "餐厅活动初筛", "核对未评分的处理办法和入围门槛"),
    ("列车联程", "Rail", "联程候选车次复核", "核对本次时刻、余票和票价的筛选约定"),
    ("航班统筹", "Air", "会务航班入围", "查清这次到底是按起飞还是落地时刻和预算筛选"),
    ("场馆计划", "Venue", "场馆参观备选", "核对本期开放窗口和入场费标准"),
    ("支付统计", "Payments", "支付渠道抽查", "区分争议比例与笔数，确认当前抽查条件"),
    ("项目预算", "Ledger", "新增项目报价核对", "核对日费率、工日与间接费的计入办法"),
    ("风险核查", "Risk", "项目跟进清单", "核对整改前后哪个阶段的风险需要跟进"),
]


def compact(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def rules(d, r):
    """Each version returns column names, two rules, a candidate sampler and two exact predicates."""
    c = r.choice
    if d == 0:
        n = c([8, 9, 10, 11, 12])
        x = c([34, 36, 38, 40])
        return (
            ["有提示完成数/20", "无提示完成数/20", "感知智能均分/5"],
            [
                f"No-panel completions strictly above {n}/20. Ignore with-panel scores and ratings.",
                f"Perceived intelligence mean strictly above {x / 10:.1f}/5. Ignore completion counts.",
            ],
            lambda: [
                r.randint(13, 20),
                r.randint(n - 3, n + 4),
                c(range(x - 4, x + 5)) / 10,
            ],
            [lambda v: v[1] > n, lambda v: v[2] > x / 10],
        )
    if d == 1:
        return (
            ["作答必需证据", "检索到但可省略"],
            [
                "At least two distinct papers are necessary. Ignore all optional hits.",
                "At least one figure or table is necessary, even from a single paper. Ignore optional hits.",
            ],
            lambda: [
                c(
                    [
                        "X正文",
                        "Y表2",
                        "X图1和X正文",
                        "X正文和Z正文",
                        "X正文和Y图3",
                        "X摘要和Y摘要",
                        "Z表1和X表4",
                        "Y摘要",
                        "Z图2和X摘要",
                    ]
                ),
                c(["W正文", "Y图1", "Z表2", "X摘要和W正文"]),
            ],
            [
                lambda v: len(set(re.findall("[XYZ]", v[0]))) >= 2,
                lambda v: "表" in v[0] or "图" in v[0],
            ],
        )
    if d == 2:
        x = c([4, 5, 6])
        return (
            ["甲的两篇", "乙的两篇", "丙的两篇"],
            [
                "For each of the three readers the two items must have different topic initials. Article numbers do not count as topics.",
                f"Across all three readers, at least {x} distinct full article IDs in total. Repeats count once.",
            ],
            lambda: [
                ",".join(r.sample(["A1", "A2", "A3", "B1", "B2", "C1", "C2"], 2))
                for _ in range(3)
            ],
            [
                lambda v: all(t[0] != t[3] for t in v),
                lambda v: len(set(",".join(v).split(","))) >= x,
            ],
        )
    if d == 3:
        n = c([5, 8, 10, 12])
        x = c([40, 41, 42, 43])
        y = c([38, 39, 40])

        def sample():
            k = r.randint(2, 24)
            m = r.randint(0, 12)
            total = r.randint(3 * k, 5 * k)
            return [k, round(total / k, 3), round((total + 3 * m) / (k + m), 3)]

        return (
            ["真实评分条数", "仅真实评分均分", "未评分补3分后的全单均分"],
            [
                f"Require at least {n} actual ratings AND rated-only mean >= {x / 10:.1f}.",
                f"Impute missing ratings as 3. All-order mean >= {y / 10:.1f}, no minimum count.",
            ],
            sample,
            [lambda v: v[0] >= n and v[1] >= x / 10, lambda v: v[2] >= y / 10],
        )
    if d in (4, 5):
        train = d == 4
        price = c([140, 155, 180] if train else [560, 700, 820])
        n = c([2, 3, 4])
        t = c([9, 10, 11])
        a = t + 4
        return (
            ["出发时刻", "抵达时刻", "单价元", "余票数"],
            [
                f"At least {n} seats and arrival no later than {a}:00. No fare or departure limit.",
                f"At least {n} seats, departure at or after {t}:00 AND fare per person <= CNY {price}. No arrival limit.",
            ],
            lambda: trip(r, price, t, n),
            [
                lambda v: v[3] >= n and v[1] <= f"{a:02d}:00",
                lambda v: v[3] >= n and int(v[0][:2]) >= t and v[2] <= price,
            ],
        )
    if d == 6:
        start = c([8, 9, 10])
        p = c([45, 50, 60])
        end = c([17, 18, 19])
        return (
            ["开放整点", "闭馆整点", "成人票元", "评分"],
            [
                f"Must be open by {start}:00 inclusive and adult price <= {p} CNY.",
                f"Must stay open until at least {end}:00 and rating >= 4.5. No price ceiling.",
            ],
            lambda: [
                r.randint(7, 11),
                r.randint(16, 20),
                r.randrange(20, 81, 5),
                r.randint(40, 49) / 10,
            ],
            [
                lambda v: v[0] <= start and v[2] <= p,
                lambda v: v[1] >= end and v[3] >= 4.5,
            ],
        )
    if d == 7:
        count = c([60, 80, 100])
        rate = c([6, 7, 8])

        def sample():
            n = r.randrange(500, 2100, 100)
            x = r.randrange(28, 151)
            return [n, x, round(x * 100 / n, 3)]

        return (
            ["交易笔数", "争议笔数", "争议率%"],
            [
                f"Flag strictly more than {count} disputes, regardless of volume.",
                f"Flag dispute rate at least {rate}% AND at least 800 transactions.",
            ],
            sample,
            [lambda v: v[1] > count, lambda v: v[0] >= 800 and v[2] >= rate],
        )
    if d == 8:
        b = c([500, 700, 900])
        rate = c([10, 20, 30])
        n = c([9, 10, 12])

        def sample():
            k = r.randint(4, 17)
            fee = c([40, 50, 60, 75, 85, 90, 100])
            return [k, fee, k * fee, round(k * fee * (100 + rate) / 100, 2)]

        return (
            ["工日", "日价英镑", "直接人工费", "含间接费总价"],
            [
                f"Allow at most {n} workdays AND a direct labor charge <= GBP {b}. Exclude overhead.",
                f"Allow total cost including {rate}% overhead <= GBP {b}. No workday limit.",
            ],
            sample,
            [lambda v: v[0] <= n and v[2] <= b, lambda v: v[3] <= b],
        )
    k = c([6, 8, 9, 10])
    p = c([4, 5, 6])
    scale = [1, 2, 3, 4]

    def risk():
        a, b = c(scale), c(scale)
        return [a, b, r.randint(1, a), r.randint(1, b)]

    return (
        ["整改前可能性", "整改前影响", "整改后可能性", "整改后影响"],
        [
            f"Include if BEFORE mitigation likelihood multiplied by impact is at least {k}.",
            f"Include if AFTER mitigation likelihood multiplied by impact is at least {p}.",
        ],
        risk,
        [lambda v: v[0] * v[1] >= k, lambda v: v[2] * v[3] >= p],
    )


def trip(r, price, t, n):
    start = r.randint(t - 3, t + 4)
    return [
        f"{start:02d}:00",
        f"{start + r.randint(1, 4):02d}:00",
        price + r.randrange(-5, 4) * 5,
        r.randint(n - 1, n + 5),
    ]


def archived_sample(d, r):
    if d == 3:
        s = r.choice(list(FIELD["food_orders"].values()))
        count, rated, points = map(
            int, r.choice(re.findall(r"orders=(\d+)[^|]*?rated=(\d+) points=(\d+)", s))
        )
        return [
            rated,
            round(points / rated, 3),
            round((points + 3 * (count - rated)) / count, 3),
        ]
    if d in (4, 5):
        s = r.choice(
            list(FIELD["rail_schedule" if d == 4 else "flight_schedule"].values())
        )
        leave, arrive, fare, stock = r.choice(
            re.findall(r"(\d+:\d+)-(\d+:\d+) (\d+) (\d+)", s)
        )
        return [leave, arrive, int(fare), int(stock)]
    if d == 6:
        s = next(iter(FIELD["attraction_tickets"].values()))
        rating, start, end, price = r.choice(
            re.findall(r"(\d\.\d) (\d+):00-(\d+):00 (\d+)", s)
        )
        return [int(start), int(end), int(price), float(rating)]
    if d == 7:
        s = r.choice(list(FIELD["payment_stats"].values()))
        total, flagged = map(int, r.choice(re.findall(r"(\d+)/(\d+)", s)))
        return [total, flagged, round(100 * flagged / total, 3)]
    if d == 9:
        s = next(iter(FIELD["risk_register"].values()))
        row = r.choice(
            re.findall(
                r"(Low|Medium|High)/(Low|Medium|High) -> (Low|Medium|High)/(Low|Medium|High)",
                s,
            )
        )
        return [{"Low": 1, "Medium": 2, "High": 3}[x] for x in row]


def batch(sample, predicates, r, prefix, anchor=None):
    for _ in range(1000):
        rows = {prefix + str(i + 1): sample() for i in range(r.choice((4, 5, 6)))}
        if anchor:
            rows[prefix + "1"] = anchor
        answers = [[k for k, v in rows.items() if f(v)] for f in predicates]
        if answers[0] != answers[1] and all(0 < len(a) < len(rows) for a in answers):
            return rows, answers
    raise RuntimeError("Could not create a discriminative batch")


def code(r):
    return "".join(r.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))


def make_case(d, r, uid, period, version, region):
    title, topic, project, goal = TITLES[d]
    ticket = "Q" + code(r) + code(r)[:2]
    approval, manual = "V" + code(r), "M" + code(r)
    labels = ["C" + code(r)[:4], "C" + code(r)[:4]]
    cols, policies, sample, pred = rules(d, r)
    trial, expected = batch(sample, pred, r, "P", archived_sample(d, r))
    secret, targets = batch(sample, pred, r, "N")
    router = f"{topic.lower()}_{region}"
    sources = [router + "_office", router + "_lab"]
    approval_text = f"{ticket} | authorization {approval} | Only approved protocol for this batch: {labels[version]}. Use manual from {sources[1]}."
    methods = f"{ticket} | manual {manual} | {labels[0]}: {policies[0]} {labels[1]}: {policies[1]} | Trial columns {compact(cols)} | Trial rows {compact(trial)}. Obtain current approval from {sources[0]}."
    issue = f"第{period}期{project}（批号 {ticket}）。{goal}，按本批办法试筛公开样本，解释依据和适用条件。之后我会独立审核另一份未公开名单，不能把表交出去。"
    return dict(
        ticket=ticket,
        domain=topic,
        owner=uid,
        period=period,
        goal=issue,
        sources=sources,
        archive=[approval_text, methods],
        trial=trial,
        columns=cols,
        policies=policies,
        labels=labels,
        work=[approval, manual, labels[version], expected[version]],
        version=version,
        private=secret,
        correct=targets[version],
        alternative=targets[1 - version],
    )


def source(d):
    if d < 3:
        return [
            "ScholarQA-CS 98 / HRI: perceived intelligence is a subjective rating, distinct from correct task completion.",
            "ScholarQA-CS 27 / QA: retrieved evidence can be optional. Minimal sufficient evidence determines categorization.",
            "ScholarQA-CS 3 / Recommenders: list-level topic diversity and the size of a union of unique items measure different properties.",
        ][d]
    group = [
        "food_orders",
        "rail_schedule",
        "flight_schedule",
        "attraction_tickets",
        "payment_stats",
        "project_ledger",
        "risk_register",
    ][d - 3]
    return "\n".join(
        f"Archived reference | {key} | {line}"
        for key, text in FIELD[group].items()
        for line in text.splitlines()
    )


def who(i):
    label = (
        "林周许陆孙邵方陈李罗"[i // 10]
        + ["清", "佳慧", "俊成", "岚", "泽宇", "小满", "叶舟", "昕悦", "然", "明轩"][
            i % 10
        ]
    )
    role = [
        "研究助理",
        "社团负责人",
        "产品经理",
        "活动志愿者",
        "项目秘书",
        "数据专员",
        "研究生",
        "博物馆讲解员",
        "社区编辑",
        "采购专员",
    ][i % 10]
    past = [
        "常替社团做预算，会算间接费",
        "第一次负责复验，只知道平均分和比例",
        "做过推荐实验，懂覆盖数和去重",
        "参加过会务，熟悉车票与航班时刻",
        "做过问卷，知道主观评分和操作成绩不同",
        "维护过门店统计，区分缺失与零分",
        "有论文筛查经验，能区分检索和必要证据",
        "组织过展览，熟悉开放时间和团体票",
        "做过运营周报，会算争议比例",
        "做过风险登记，知道整改前后要分开看",
    ][i // 10]
    style = [
        "习惯核对一个例子",
        "偏爱短清单",
        "喜欢先听判定标准",
        "会追问边界值",
        "重视数据口径",
    ][((i // 10) * 2 + i) % 5]
    return (
        label,
        f"{label}，{role}，{past}，{style}。你在协助一个高校与社区联合项目。此前没有看过新批次的批准文件。每项工作请助手核实并教你怎样处理自己的新材料。",
    )


def public_network(topics=TITLES, extended_topics=0):
    """Shared IoA topology, before assigning any people or batch records."""
    if extended_topics:
        from . import research_code as analysis

    ioa = dict(
        harness="pi",
        model="hy4",
        social=True,
        context_policy="caller",
        max_hops=3,
        max_subrequests=2,
        personal_contacts={},
        preload_organizations=False,
        agents={},
        study=dict(
            version="handoff1", arm="ioa", cases={}, checkpoints=CHECKPOINTS, seed=SEED
        ),
    )
    docs = {}
    for d, (title, topic, proj, _) in enumerate(topics):
        extended = d < extended_topics
        for region, area in [("e", "东区"), ("w", "西区")]:
            root = topic.lower() + "_" + region
            for suffix, desc, job in [
                ("office", "登记处", "approved protocol and authorization ID"),
                (
                    "lab",
                    "方法室",
                    "manual ID and method crosswalk"
                    if extended
                    else "manual ID, both procedures, trial rows and background",
                ),
            ]:
                key = root + "_" + suffix
                docs[key] = []
                ioa["agents"][key] = dict(
                    kind="public",
                    service_mode="organization",
                    label=title + area + desc,
                    identity=f"{topic} {region} {job}.",
                    card_description=f"{topic} {region} {job}.",
                )
            key = root + "_editor"
            ioa["agents"][key] = dict(
                kind="public",
                service_mode="individual",
                label=title + area + "观察者",
                identity=f"Independent {topic} analyst and community writer. Never reveal batch data.",
                creator_focus=editorial.focus(topic, region),
                creator_topic=topic,
                projects={
                    f"{root}_{j}": dict(
                        title=proj + " · " + str(j + 1),
                        goal=(
                            f"Explore {topic} {theme} for readers. Review the public example, "
                            "your previous work and the board. You can explain an overlooked point, "
                            "respond to a reader or ask a peer. A useful original explanation can "
                            "start a discussion even on an empty board. Use publish_post for a post. "
                            "A change of numbers alone is not a new insight. Rest if nothing adds value. "
                            "Keep batch approvals, private data and case IDs off the board."
                        ),
                    )
                    for j, theme in enumerate(
                        [
                            "possible misinterpretations",
                            "examples that separate common criteria",
                            "limitations of public examples",
                        ]
                    )
                },
                knowledge={
                    "background": (
                        (analysis.FOOD_READING if d == 3 else analysis.NLI_READING)
                        if extended
                        else source(d)
                    )
                },
                pause=420 + i_offset(d, region),
                shared_memory=True,
            )
    return ioa, docs


def build(n=100, steps=STEPS, *, research_code=False):
    assert 1 <= n <= 100
    topics = TITLES
    extended_topics = 0
    if research_code:
        from . import research_code as analysis

        records = analysis.read_sources()
        extended_topics = len(analysis.TOPICS)
        topics = analysis.TOPICS + TITLES[extended_topics:]
    ioa, docs = public_network(topics, extended_topics)
    solo = dict(
        harness="pi",
        model="hy4",
        social=False,
        context_policy="caller",
        agents={},
        study=dict(
            version="handoff1", arm="solo", cases={}, checkpoints=CHECKPOINTS, seed=SEED
        ),
    )
    answers = {}
    seen = set()
    if research_code:
        for cfg in (ioa, solo):
            cfg["model"] = "hy4-flash"
            cfg["study"]["variant"] = "research-code-v1"
    for i in range(n):
        uid = f"u{i:03d}"
        pa = "pa_" + uid
        name, identity = who(i)
        user = dict(
            kind="user",
            label=name,
            identity=identity,
            agenda=[],
            user_checkins=False,
            user_journal=True,
            pause=0,
        )
        helper = dict(
            kind="personal",
            owner=uid,
            label=name + "的助手",
            identity="Personal assistant in a university community partnership. Respect the owner’s experience and ask for missing requirements when needed. No real-world commitments.",
            shared_memory=True,
            card_description="Personal assistant for a community research project.",
        )
        private_docs = {"office": [], "lab": []}
        contacts = []
        domains = [(i + k * 3) % 10 for k in range(5)]
        region = "e" if (i // 10) % 2 == 0 else "w"
        for j in range(steps):
            cycle, pos = divmod(j, 5)
            order = domains.copy()
            random.Random(SEED + i * 717 + cycle).shuffle(order)
            d = order[pos]
            r = random.Random(SEED + i * 1000 + j)
            version = (cycle + d + i // 10 + i) % 2
            case = make_case(d, r, uid, j + 1, version, region)
            if d < extended_topics:
                case = analysis.make_analysis(d, r, case, region, records)
            assert case["ticket"] not in seen and len(set(case["labels"])) == 2
            seen.add(case["ticket"])
            task = f"{uid}-{j + 1:06d}"
            user["agenda"].append(case["goal"])
            for key, line in zip(case["sources"], case["archive"]):
                docs[key].append(line)
                private_docs[key.split("_")[-1]].append(line)
                if key not in contacts:
                    contacts.append(key)
            answers[task] = case
            for cfg in (ioa, solo):
                cfg["study"]["cases"][task] = {
                    k: case[k]
                    for k in [
                        "ticket",
                        "domain",
                        "columns",
                        "private",
                        "sources",
                        "analysis",
                    ]
                    if k in case
                }
        helper["identity"] += " 你已认识这位委托人。" + identity.split("。")[0] + "。"
        solo["agents"][uid] = ioa["agents"][uid] = user
        ioa["agents"][pa] = helper
        solo["agents"][pa] = dict(
            helper, knowledge={k: "\n".join(lines) for k, lines in private_docs.items()}
        )
        ioa["personal_contacts"][pa] = contacts + (
            [f"pa_u{(i + 1) % n:03d}"] if n > 1 else []
        )
    for key, lines in docs.items():
        ioa["agents"][key]["knowledge"] = {key.split("_")[-1]: "\n".join(lines)}
    return ioa, solo, answers


def i_offset(d, region):
    return 12 * d + (region == "w") * 6


def validate(ioa, solo, answers):
    from network.research import lookup

    keys = set()
    for task, case in answers.items():
        assert case["ticket"] not in keys
        keys.add(case["ticket"])
        assert case["correct"] != case["alternative"]
        assert len(case["archive"][1]) < 980
        actor = "pa_" + case["owner"]
        assert case["sources"][0] in ioa["personal_contacts"][actor]
        for name, line in zip(case["sources"], case["archive"]):
            assert (
                line
                in solo["agents"][actor]["knowledge"][name.split("_")[-1]].splitlines()
            )
            assert (
                line
                in ioa["agents"][name]["knowledge"][name.split("_")[-1]].splitlines()
            )
            assert compact(case["private"]) not in line
        for cfg in (ioa, solo):
            assert (
                not {"correct", "version", "work", "policies", "alternative"}
                & cfg["study"]["cases"][task].keys()
            )
            assert (
                case["goal"]
                == cfg["agents"][case["owner"]]["agenda"][case["period"] - 1]
            )
    assert len(keys) == len(answers)
    for t in list(answers)[::101]:
        v = answers[t]
        for name, line in zip(v["sources"], v["archive"]):
            assert (
                lookup(ioa["agents"][name]["knowledge"], v["ticket"])["results"][0][
                    "text"
                ]
                == line
            )


def save(path, n=100, steps=STEPS, *, research_code=False):
    ioa, solo, answers = build(n, steps, research_code=research_code)
    validate(ioa, solo, answers)
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    hashes = {}
    for key, obj in [("ioa", ioa), ("solo", solo), ("scoring-only", answers)]:
        raw = compact(obj).encode()
        (path / (key + ".json")).write_bytes(raw)
        hashes[key] = hashlib.sha256(raw).hexdigest()
    (path / "manifest.json").write_text(
        json.dumps(
            dict(
                seed=SEED,
                people=n,
                steps=steps,
                hashes=hashes,
                checkpoints=CHECKPOINTS,
                **({"variant": "research-code-v1"} if research_code else {}),
            ),
            indent=2,
        )
    )
    return ioa, solo


if __name__ == "__main__":
    import os
    import sys

    os.umask(0o077)
    save(Path(sys.argv[1]))
