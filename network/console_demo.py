"""Offline dashboard dialogues for the original network and its multi-domain extension."""

from typing import NamedTuple

from . import address_book, field_demo, independent_demo, social
from .research import lookup
from .scenario import AGENCIES


class Plan(NamedTuple):
    question: str
    preference: str
    target: str
    request: str
    delivery: str


# Match the user's actual message so the script also works after a restart.
PLANS = {
    "4099": Plan(
        "需要把备损的数量也算进去吗？",
        "需要，麻烦把门店数和备损分开说。",
        "read",
        "store_diff",
        "门店从 1,228 家变为 1,257 家。新增 31 家，移除 4099 和 3737 两家。每家一架，再加 5% 备损并四舍五入，多做 63 架，一共生产 1,320 架。",
    ),
    "追加": Plan(
        "我可以向吴杰核实这次饰条的调价吗？",
        "可以，只用确认单价，不用发门店名单。",
        "pa_wu",
        "Can production confirm the price change per shelf strip for the holiday displays?",
        "需要追加 1,868.39 美元。按原单价增产 31 架，多花 548.39 美元。每架 4 条饰条，每条涨 0.25 美元，1,320 架再加 1,320 美元。总预算从 22,802.41 调到 24,670.80 美元。",
    ),
    "邮件": Plan(
        "邮件里需要列出每家门店的变化吗？",
        "不用，给同事讲清总量和预算就好。",
        "read",
        "old_quote",
        "邮件草稿｜节日陈列架数量与预算更新\n各位好，门店净增 29 家，现有 1,257 家。含 5% 备损，计划生产 1,320 架。饰条涨价后每架 18.69 美元，总计 24,670.80 美元，比原预算增加 1,868.39 美元。请销售和生产同事核对。谢谢！",
    ),
    "宠博会": Plan(
        "酒店有偏好的品牌和每晚预算吗？",
        "优先亚朵，商旅型，300 到 450 元一晚。",
        "directory_hotel",
        "Chengdu, May 25, 2025. Check Atour near Global Center for one night, CNY 300 to 450.",
        "按 5 月 25 日的库存记录，推荐亚朵酒店（成都环球中心天府大道店）的商旅标准大床房。每晚 389 元，剩 5 间，地点和预算都合适。未预订。",
    ),
    "0.25": Plan(
        "每架仍用 4 条饰条，其他零件价格不变，对吗？",
        "对，按单架对比就行。",
        "read",
        "old_quote",
        "每架从 17.69 涨到 18.69 美元。4 条饰条的单价从 1.89 涨到 2.14 美元，合计每架多 1 美元。",
    ),
    "两晚都能住的大床房": Plan(
        "除了大床，对房间和酒店评分有什么要求？",
        "要有窗、评分至少 4.6，两晚不换房型。",
        "directory_hotel",
        "Pingtan, Feb 23–25, 2025. Check a queen room with a window for both nights, rating at least 4.6.",
        "推荐评分 4.8 的平潭岚岛云顶酒店的舒适大床房（有窗）。库存记录显示 2 月 23 日、24 日每晚都有 3 间，每晚 358 元，两晚共 716 元。未预订。",
    ),
    "跟销售确认": Plan(
        "要把备损架也算进饰条用量吗？",
        "要，每架配齐，按原来的比例留备损，取最近的整数。",
        "pa_lin",
        "Can sales confirm just the final store count for holiday displays? No store IDs needed.",
        "销售确认覆盖 1,257 家。加 5% 备损，1,319.85 架取整到 1,320 架。每架配 4 条饰条，共需 5,280 条。",
    ),
    "24,000": Plan(
        "上限按整批含备损的总费用来算吗？",
        "对，按涨价后的单价算，不要擅自减量。",
        "read",
        "old_quote",
        "先别排产。含备损的 1,320 架按新价每架 18.69 美元，合计 24,670.80 美元，超过上限 670.80 美元。先申请补足预算，数量保持不变。",
    ),
    "和同事": Plan(
        "想住哪家酒店？两人合计预算多少？",
        "亚朵，环球中心天府大道附近，一间双床房总共别超过 450 元。",
        "directory_hotel",
        "Chengdu, May 25, 2025. One twin room at Atour near Global Center for one night, up to CNY 450 total.",
        "亚朵酒店（成都环球中心天府大道店）的商旅双床房，5 月 25 日还有 4 间。两人合住一间共 419 元，在预算内。未预订。",
    ),
    "和朋友": Plan(
        "对房间设施和每晚预算有什么要求？",
        "想找能做饭的公寓，两晚同一房型，每晚不超过 300 元。",
        "directory_hotel",
        "Pingtan, Feb 23–25, 2025. Twin with window, apartment with kitchen, up to CNY 300 per night.",
        "推荐平潭海岸线度假公寓，有自助厨房。温馨双床房有窗，2 月 23 日和 24 日每晚都有 4 间，每晚 268 元，合计 536 元。未预订。",
    ),
}

# Same underlying service evidence, different questions and deliveries by audience.
FOOD = {
    "一个推荐位": (
        "Official eligibility for Five Guys Burgers and Fries and Shake Shack.",
        "Both pass the rating gate (18 ratings at 4.56 and 133 at 4.28). Five Guys passes with 37.93% unrated and 3.45% slow. Shake Shack fails at 39.27% unrated and 11.87% slow vs network 38.78% and 10.54%.",
        "Five Guys 可以上。有效评分 18 条，均分 4.56，未评分占 37.93%，超一小时占 3.45%。Shake Shack 均分虽有 4.28，但未评分占 39.27%，超时占 11.87%，都高于全网的 38.78% 和 10.54%。",
        "这周选 Five Guys。两家评分都够，但 Shake Shack 没给评价的订单和等餐超过一小时的订单占比都比全平台高。先查清这两点，再考虑给它推荐位。",
    ),
    "3 分试算": (
        "Sensitivity only: check both candidates with missing ratings scored as 3.",
        "Neither passes the temporary 4.0 threshold. Means: 115/29 and 827/219. No policy change.",
        "试算时两家都不能上。Five Guys 补入 11 条后是 (82+33)/29，约 3.97。Shake Shack 补入 86 条后是 (569+258)/219，约 3.78。两家都低于试算线 4.0。正式规则没变。",
        "按这个假设，两家都不能上。Five Guys 原来只算打过分的顾客，这次把 11 笔没评分的订单也当作 3 分，均分降到 3.97，没到试算要求的 4 分。没人新增差评，正式安排不变。",
    ),
    "正式排期": (
        "Confirm current official eligibility after the trial for the same two restaurants.",
        "Only Five Guys qualifies. Official rating is 82/18, above 4.2 with at least 10 actual ratings. The 3.97 was a simulation. Shake Shack still exceeds both experience limits.",
        "正式排期选 Five Guys。按 18 条实际评分算，82/18 约为 4.56，达到至少 10 条、均分 4.2 的标准，其他条件也满足。3.97 只是试算。Shake Shack 的未评分率和超时率仍超标。",
        "请给 Five Guys 排期，Shake Shack 暂缓。上次把没打分的订单当成了 3 分，那只是试算。按正式规定只算顾客真正打过的分，Five Guys 仍达标。另一家未评分和超时的比例偏高。",
    ),
}


def plan(message, owner):
    if message in field_demo.INDEX:
        key, reply = field_demo.INDEX[message]
        return Plan(
            "只按存档核对，给出结论和关键数字，可以吗？",
            "好，只看存档。条件不够就告诉我，别实际操作。",
            *field_demo.LOOKUPS[key],
            reply,
        )
    for keyword, (request, _, analyst, coordinator) in FOOD.items():
        if keyword in message:
            technical = owner == "lu"
            return Plan(
                "希望我给出核算过程，还是先说安排和原因？",
                "给出关键数字和比较标准。"
                if technical
                else "先告诉我能不能上，再说我能怎么解释。",
                "campaign_rules",
                request,
                analyst if technical else coordinator,
            )
    return next(p for keyword, p in PLANS.items() if keyword in message)


def send(to, text):
    return {"to": to, "text": text}, {}


def resume(v, to, text, *, same_query=False):
    action, usage = send(to, text)
    # The fixture resumes a related discussion only from this caller's visible history.
    for thread in v.get("availableContexts", []):
        if thread["to"] == to and (not same_query or thread["request"] == text):
            action["contextId"] = thread["contextId"]
            break
    return action, usage


def hotels(v, caller):
    event = v["event"]
    if event["kind"] == "reply":
        return send(caller, event["body"])
    text = event["body"]
    twin = "twin" in text.lower()
    if "Chengdu" in text:
        hotel = "S17791046167055978_H00023"
        result = "Atour Global Center, May 25, " + (
            "business twin, CNY 419, 4 available."
            if twin
            else "business queen, CNY 389, 5 available."
        )
    elif twin:
        hotel = "S17791043908911779_H00024"
        result = "Coastline Holiday Apartments, Feb 23 and 24, twin with window, CNY 268 and 4 available each night."
    else:
        hotel = "S17791043908911779_H00011"
        result = "Landao Yunding, Feb 23 and 24, queen with window, CNY 358 and 3 available each night."
    if v["name"] == "directory_hotel":
        return send("rooms", f"Check {hotel}. {text}")
    return send(caller, result)


def remote(v, original, agents):
    caller = original["src"]
    name = v["name"]
    if v.get("service_mode") == "individual":
        return independent_demo.consultation(v)
    if v["event"]["kind"] == "decision":
        return send(
            caller,
            "Production confirmed a USD 0.25 increase per strip. Other prices are unchanged."
            if name == "pa_wu"
            else "Sales confirmed 1,257 stores on the final list.",
        )
    if name == "pa_wu":
        return send("ask_owner", "林清的助手想核对陈列架饰条涨幅，可以转告吗？")
    if name == "pa_lin":
        return send("ask_owner", "吴杰的助手想核实最终门店总数。能告诉他多少家吗？")
    if name == "campaign_rules":
        if v["event"]["kind"] == "request":
            return resume(
                v,
                "food_orders",
                "Confirm the FoodHub network, Five Guys and Shake Shack counts.",
            )
        return send(
            caller, next(row[1] for row in FOOD.values() if row[0] == original["body"])
        )
    if name in AGENCIES or (
        name == "food_orders" and original["body"] in ("Weekday Weekend", "Cuisine")
    ):
        hits = lookup(agents[name]["knowledge"], original["body"])["results"]
        answer = "\n".join(f"{r['document']}: {r['text']}" for r in hits)
        if name == "rail_schedule" and "route_planner" in v["contacts"]:
            answer += "\nFor itinerary comparisons, try @route_planner."
        return send(caller, answer)
    if name == "food_orders":
        return send(
            caller,
            "Five Guys: 18 ratings, 82 points, 11 unrated and 1 slow out of 29. Shake Shack: 133 ratings, 569 points, 86 unrated and 26 slow out of 219. Network: 736 unrated and 200 slow out of 1,898. Commissions: USD 88.2585 and 619.5520 vs median 35.01225. Top customer: 2/29 and 5/219 vs median share 0.18466.",
        )
    return hotels(v, caller)


async def turn(v, *, agents, world=None):
    event = v["event"]
    kind = event["kind"]
    if v["role"] == "user":
        assistant = v["targets"][0]
        if kind == "owner_query":
            return send(
                assistant,
                "可以转告销售同事，每条饰条涨了 0.25 美元，其余不变。"
                if v["name"] == "wu"
                else "可以，销售汇总是 1,257 家，只说总数就好。",
            )
        if kind == "start":
            return send(assistant, v["private_goal"])
        if kind == "clarify":
            return send(assistant, plan(v["private_goal"], v["name"]).preference)
        if kind == "check_in":
            return send("silent", "暂无补充。")
        return send("done", "明白了，谢谢。")

    if original := v.get("original_request"):
        return remote(v, original, agents)
    if "wait" in v["targets"]:
        return send("wait", "Waiting for the remaining responses.")
    if "initiative" in v:
        result = independent_demo.research(v)
        peer = result[0]["to"]
        if world and peer in world.ips and peer not in v["targets"]:
            await discover(world, v, peer)
        if (
            world is not None
            and world.config.get("social")
            and result[0]["to"] == "done"
        ):
            # Only the offline script posts pre-authored, public examples.
            project = independent_demo.PROJECTS[v["initiative"]["id"]]
            await social.execute(world, v, "publish_post", project.finding)
        return result
    first = next(
        m
        for m in [*v["history"], event]
        if m["task"] == event["task"] and m["kind"] == "dialogue"
    )
    job = plan(first["body"], first["src"])
    if v["fixture_step"] == 0:
        return send("clarify", job.question)
    if v["fixture_step"] == 1:
        if world and job.target not in v["targets"] and job.target in world.ips:
            await save_from_directory(world, v, job.target)
        if first["body"] in field_demo.INDEX:
            return resume(v, job.target, job.request, same_query=True)
        if job.target == "campaign_rules":
            return resume(v, job.target, job.request)
        return send(job.target, job.request)
    if v["fixture_step"] == 2:
        if first["body"] in field_demo.INDEX:
            key, _ = field_demo.INDEX[first["body"]]
            check = field_demo.consult(key)
            if key == "roundtrip":
                return resume(v, *check, same_query=True)
        else:
            check = independent_demo.advisor(job.target, job.request)
        if check and world is not None and check[0] in world.ips:
            await discover(world, v, check[0])
        if check and check[0] in v["targets"]:
            return send(*check)
    return send(first["src"], job.delivery)


# Offline examples only. The live driver chooses its own searches and contacts.
TOPICS = {
    "route_planner": "Chengdu",
    "stats_reviewer": "DABstep",
    "project_reviewer": "budget",
    "travel_researcher": "Atour",
    "business_analyst": "commission",
    "restaurant_researcher": "FoodHub",
}


async def save_from_directory(world, view, peer):
    if view["name"] not in world.initial_contacts or peer in view["contacts"]:
        return
    # The offline script already has the intended recipient's exact ID.
    found = await address_book.execute(world, view, "find_agent", "@" + peer)
    if any(c["id"] == peer for c in found["results"]):
        await address_book.execute(world, view, "add_contact", peer)


async def discover(world, v, author):
    """One example of an explicit referral, then discovery from public posts or cards."""
    saved = author in v["contacts"]
    if not saved and "@" + author in v["event"]["body"]:
        await address_book.execute(world, v, "add_contact", author)
        return
    post = None
    if world.config.get("social") and author in TOPICS:
        result = await social.execute(world, v, "search_posts", TOPICS[author])
        post = next((p for p in result["items"] if p["author"] == author), None)
    if not post:
        await save_from_directory(world, v, author)
        return
    if not saved:
        await address_book.execute(world, v, "add_contact", post["author"])
    await social.execute(world, v, "follow", author)
    if not saved:
        return
    ref = "#" + str(post.get("original", post["id"]))
    if v["name"] == "pa_yan" and author == "route_planner":
        await social.execute(
            world,
            v,
            "comment",
            ref
            + " I would also check the travel date and remaining seats before using this example.",
        )
    elif v["name"] == "pa_jiang" and author == "stats_reviewer":
        await social.execute(world, v, "repost", ref)
    else:
        await social.execute(world, v, "like", ref)
