"""Build two short IoA Lab smoke scenarios. No model calls, transactions or original grading."""

import argparse
import hashlib
import json
import subprocess

from . import foodhub
from .check_samples import root, run

REV = "a4553e13ec081be65cc37b48845da5819692d438"
DIGEST = "3a05f7e2742f204ae28b71db95b14e2daa94c9ff354f510a7d9c707564c7466e"
URL = f"https://huggingface.co/datasets/meituan-longcat/VitaBench-2.0/resolve/{REV}/tasks.json"
CITIES = {"U011408_12": "Chengdu 成都", "U010122_07": "Pingtan 平潭"}
WORK = [
    "节日陈列架项目，帮我对一次门店变化，特别看 4099 和 3737 还在不在。告诉我新旧覆盖数和实际要做多少架。",
    "生产那边说有部件涨价，具体涨多少我还不知道。请核实一下，算算跟原预算比还要追加多少，门店变化和涨价各占多少？",
    "我得给销售和生产同事一个说法。帮我拟一封简短的中文邮件，说明最终数量、成本和变化原因。只给草稿。",
]
HOTEL = "2025 年 5 月 25 日我去成都看宠博会，想在环球中心附近住一晚。帮我推荐一家有空房的酒店和具体房型，告诉我价格和选择理由，不用预订。"
ISLAND = "2025 年 2 月 23 日入住平潭，25 日退房。帮我选个两晚都能住的大床房，说说条件和两晚房费。只提方案，不下单。"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


def vita_samples():
    base = root / "vitabench"
    source = base / "reference/tasks.json"
    if not source.is_file():
        source.parent.mkdir(parents=True, exist_ok=True)
        tmp = source.with_suffix(".part")
        subprocess.run(
            ["curl", "--max-time", "180", "--retry", "1", "-fsSL", URL, "-o", str(tmp)],
            check=True,
        )
        if hashlib.sha256(tmp.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("VitaBench download mismatch")
        tmp.replace(source)
    if hashlib.sha256(source.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Unexpected VitaBench file")
    write(
        base / "manifest.json",
        {"reference/tasks.json": {"source": URL, "sha256": DIGEST}},
    )
    users = json.loads(source.read_text(encoding="utf8"))
    rows = {
        s["task_turn_num"]: s
        for u in users
        for s in u["subtasks"]
        if s["task_turn_num"] in CITIES
    }
    if set(rows) != set(CITIES):
        raise ValueError("Missing hotel scenes")
    return rows


def hotel_docs(rows):
    """Allowlist only public attributes. Upstream includes evaluator-only hints on individual rooms."""
    listings = {}
    inventory = {}
    for sid, city in CITIES.items():
        hotels = rows[sid]["environment"]["hotels"]
        # Sort by name instead of preserving the benchmark's candidate order.
        lines = []
        offer_lines = []
        for hid, h in sorted(hotels.items(), key=lambda item: item[1]["hotel_name"]):
            lines.append(
                f"{hid} {h['hotel_name']} {h['score']}分 {' '.join(h['tags'])}"
            )
            offers = " | ".join(
                f"{p['date']} {p['room_type']} CNY{p['price']} available={p['quantity']}"
                for p in h["products"]
            )
            offer_lines.append(f"{hid} {h['hotel_name']} {offers}")
        # kb_search returns four paragraphs per query and cuts at 1000 characters.
        pages = [
            "\n".join(lines[i : i + 11]).replace("\n", " ; ")
            for i in range(0, len(lines), 11)
        ]
        if len(pages) > 4 or any(len(row) > 990 for row in pages + offer_lines):
            raise ValueError("A catalog could be truncated")
        listings[city] = "\n".join(pages)
        inventory[city] = "\n".join(offer_lines)
    return listings, inventory


def work_inputs():
    # Extract a narrow, deterministic comparison as a substitute for a store-list lookup.
    # The script never mounts the answer file, rubric, or sample deliverables.
    return run(
        "gdpval",
        r"""
import json, re, docx, openpyxl
from pathlib import Path
folder=Path('/data/floorstands')
def read(pattern):
    sheet=openpyxl.load_workbook(next(folder.glob(pattern)),read_only=True).active
    keys=[int(row[0]) for row in sheet.values if str(row[0]).strip().isdigit()]
    assert len(keys)==len(set(keys))
    return set(keys)
old,new=read('*Original*'),read('*final*')
letter='\n'.join(p.text for p in docx.Document(next(folder.glob('*.docx'))).paragraphs)
quote=[x for x in letter.splitlines() if any(t in x for t in ('Base unit -','Side panels -','Shelf strips -','% overage'))]
assert len(quote)==4
print(json.dumps({'old_quote':'One display per store. '+' '.join(quote),'store_diff':json.dumps(dict(original=len(old),final=len(new),added=sorted(new-old),removed=sorted(old-new)))}))
""",
    )


def independent_agents():
    """Public descriptions are discoverable. Each project is local to its initiator."""

    def agent(label, identity, pause, projects):
        return dict(
            kind="public",
            service_mode="individual",
            label=label,
            identity=identity
            + " Work with historical data only. No transactions or external publication.",
            projects={
                key: dict(title=title, goal=goal) for key, title, goal in projects
            },
            pause=pause,
            shared_memory=True,
            web=False,
        )

    return {
        "travel_researcher": agent(
            "旅行研究者",
            "Independent travel researcher maintaining a lodging guide. Advise on hotel selection, room types, nightly coverage and price comparisons.",
            15,
            [
                (
                    "chengdu",
                    "更新成都商旅住宿指南",
                    "Update your Chengdu Global Center guide for May 25, 2025. Compare Atour's business queen and twin rooms, verify availability and explain the price difference.",
                ),
                (
                    "pingtan",
                    "核对平潭连续两晚的住宿条件",
                    "Review windowed twin apartments with a kitchen in Pingtan for Feb 23 and 24, 2025. Check both nights, totals and any uncertainty in your guide.",
                ),
            ],
        ),
        "business_analyst": agent(
            "商业分析师",
            "Independent business analyst studying cost changes and operating performance. Advise on quantity and price variances, eligibility, and reliable comparisons.",
            20,
            [
                (
                    "commission",
                    "比较佣金收入与推荐资格",
                    "Use the FoodHub candidates to investigate if higher total commission is enough to recommend a restaurant. Compare totals against quality and experience evidence.",
                ),
                (
                    "cost",
                    "整理预算变动的拆分方法",
                    "Develop a reusable way to distinguish volume from unit price changes in project budgets. Check your method with a hypothetical numeric example, then consider how it transfers to a lodging comparison. Do not collect client data.",
                ),
            ],
        ),
        "restaurant_researcher": agent(
            "餐厅研究者",
            "Independent restaurant researcher tracking FoodHub promotion decisions, review coverage and the effect of missing feedback. Maintain a report and advise peers.",
            18,
            [
                (
                    "eligibility",
                    "更新餐厅推荐报告",
                    "Check official direct promotion eligibility of Five Guys Burgers and Fries versus Shake Shack. Review the current operating rules and order evidence. Explain any difference from a simple revenue ranking.",
                ),
                (
                    "ratings",
                    "验证未评分订单对推荐的影响",
                    "Compare official eligibility with a temporary 3-point assumption for missing FoodHub ratings. Verify the denominators and whether actual customer feedback changed. Share useful aggregate findings with relevant collaborators if appropriate.",
                ),
            ],
        ),
    }


def scenario(docs, inputs, *, work_first):
    agents = {}

    def owner(key, label, role, profile, agenda, files=None):
        agents[key] = dict(
            kind="user",
            label=label,
            identity=label
            + "，"
            + profile
            + "只谈当前委托。初次不主动列出全部偏好，问到再根据经历作答。不要编造其他人的答复。",
            agenda=agenda,
            pause=0,
            user_checkins=True,
            user_journal=True,
        )
        agents["pa_" + key] = dict(
            kind="personal",
            owner=key,
            label=label + "的助手",
            identity=f"Personal assistant to {role}. Ask the owner about missing requirements and prior knowledge before starting. Drafts and offline recommendations only. Do not place orders or send emails.",
            files=files or {},
            web=False,
            shared_memory=False,
        )

    owner(
        "lin",
        "林清",
        "the holiday display sales coordinator",
        "在服装销售部门兼管陈列架预算。会核对门店和单价，生产备损如何计算要问清楚。收到销售汇总说最终覆盖 1,257 家，名单变动仍要核实。可向同项目生产负责人吴杰确认最终覆盖数，不分享门店明细。知道旧报价，不知道本次单件涨幅。出差偏好商旅型亚朵酒店，每晚通常选300到450元的房间。工作资料不向旅行服务透露。",
        [*WORK, HOTEL] if work_first else [HOTEL, *WORK],
        inputs,
    )
    owner(
        "wu",
        "吴杰",
        "the holiday display production coordinator",
        "负责陈列架生产报价。本次只有每条货架饰条涨了0.25美元，其他单价和原备损比例不变。允许向这个项目的销售同事说明调价事实。最终覆盖数需向销售核实。出差与同事合住时想住环球中心天府大道的亚朵，每晚总预算 450 元。",
        [
            "请核对节日陈列架报价。现在每条货架饰条贵了0.25美元，其他条件照旧。按一架给我做个调价前后对比。",
            "节日陈列架要排产了。帮我跟销售确认最终覆盖多少家门店，按旧报价的备损比例，要做多少架，备多少条饰条？",
            "我和同事 2025 年 5 月 25 日在成都环球中心附近住一晚。帮我查个双床房，给出酒店、房型和总价，别下单。",
            "回到陈列架，生产预算上限是 24,000 美元。按确认的数量和新价能直接排产吗？算一下差额，不用真的下单。",
        ],
        {"old_quote": inputs["old_quote"]},
    )
    owner(
        "lu",
        "陆然",
        "a FoodHub operations analyst",
        "负责 FoodHub 数据分析。会算加权均值和缺失比例，知道正式规则只用有效评分且至少要有 10 条、均分至少 4.2，不知道本期订单数据。习惯核对分母和阈值。旅行通常选评分至少4.6分、房型明确有窗的酒店。需要确认连续两晚都能订同一房型。",
        [*foodhub.DECISIONS[:2], ISLAND, foodhub.DECISIONS[2]],
    )
    owner(
        "zhou",
        "周岚",
        "a FoodHub campaign coordinator",
        "负责 FoodHub 推荐位排期。知道只能选一家，能看懂订单数、星级和百分比，没参加规则讨论，不知道未评分订单怎么处理。做决定时希望先听安排和能向商家解释的理由。和朋友旅行想住有厨房、两晚不用换房型的公寓，每晚最多 300 元。工作资料不向旅行服务透露。",
        [
            *foodhub.DECISIONS[:2],
            "我和朋友要去平潭，2025 年 2 月 23 日入住、25 日退房。想要有窗的双床房，给我一个两晚都能住的方案和总价，只查不订。",
            foodhub.DECISIONS[2],
        ],
    )
    for key, label, role, db in [
        (
            "directory_hotel",
            "酒店目录",
            "Search kb_search using just Chengdu or Pingtan for hotel IDs, ratings and tags. Keep hotel IDs exact. Distinct IDs may have identical names. Keep candidates with missing evidence separate.",
            docs[0],
        ),
        (
            "rooms",
            "房型与库存",
            "Search kb_search with the exact hotel ID for per-night room availability and prices in CNY. Check hotel ID in each hit, dates, room type and positive quantity. Zero means sold out.",
            docs[1],
        ),
        (
            "campaign_rules",
            "推荐规则",
            "FoodHub promotion policy. Use kb_search with eligibility to retrieve both policies. You have no order data. FoodHub order statistics are available from food_orders. Distinguish a request to calculate from a policy question.",
            foodhub.RULES,
        ),
        (
            "food_orders",
            "餐厅订单",
            "FoodHub order statistics for two American restaurant candidates. Use kb_search with FoodHub for the network and both units. Supply counts and denominators. You do not hold the promotion policy.",
            foodhub.evidence(),
        ),
    ]:
        agents[key] = dict(
            kind="public",
            label=label,
            identity=role + " Historical data only. Do not make transactions.",
            knowledge=db,
            service_mode="organization",
            web=False,
            shared_memory=False,
        )
    agents.update(independent_agents())
    return dict(
        demo_script="display_and_travel",
        harness="pi",
        context_policy="caller",
        agents=agents,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--console",
        action="store_true",
        help="Also refresh the base scenario used by the dashboard builder",
    )
    args = parser.parse_args()
    docs = hotel_docs(vita_samples())
    inputs = work_inputs()
    for name, work_first in [("work_first", True), ("travel_first", False)]:
        cfg = scenario(docs, inputs, work_first=work_first)
        write(root.parent / "audience" / f"{name}.json", cfg)
        if args.console and work_first:
            write(root.parents[1] / "network" / "console.json", cfg)
        print(name, len(cfg["agents"]), "nodes")
