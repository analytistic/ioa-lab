"""Build a fresh dashboard network. Existing experiment snapshots are self-contained."""

import json
from pathlib import Path

HERE = Path(__file__).parent

# Each strand revisits the same evidence after another assignment. Keep the
# private goals independent of the scripted responses used by the offline UI.
STRANDS = {
    "chengyu": (
        "帮我查存档里 2027 年 2 月 20 日成都到重庆的五趟车。一个人坐二等座，最早能到的是哪班？把票价和到达时间给我，别买票。",
        "回到 2 月 20 日成都到重庆的行程。现在两个人要同车坐二等座，能在下午两点前到吗？如果不能，给出最早能到的车和两人总价。",
        "那天成都到重庆又改回我一个人了，下午两点前到就行。五趟车里挑能买到的最便宜二等座，比最早能到的方案省多少？",
    ),
    "guilin": (
        "按存档里 2026 年 12 月 28 日北京去桂林的五班车，二等座靠过道，晚上七点前到。哪几班合适？两个人共多少？",
        "北京去桂林那天，改成上午十点以后才走，还要晚上七点前到。能兼顾吗？如果只放宽到达时间，最早几点能到？仍要两张靠过道二等座。",
        "回到 12 月 28 日的五趟桂林车。如果两人只图便宜，不限制时刻，同样的座位能省多少？和最早到的那班比要晚多久？",
    ),
    "return_flight": (
        "2027 年 1 月 12 日桂林回北京，按存档的四班经济舱，两个大人中午前落地。帮我挑最省钱的，列出起降时间和两人总价。",
        "桂林回北京那天，两人早上八点以后才能飞，还得赶上午饭，十二点前落地。剩哪班？比原来多花多少？",
        "把桂林返京这四个经济舱选项再核一遍。现在每人最多 600 元，八点以后起飞，能赶上午饭吗？最早能几点落地？",
    ),
    "shanghai": (
        "看 2026 年 2 月 10 日存档的北京飞上海四个班次。三人都要经济舱靠过道，中午前落地。最低总价和时刻是什么？",
        "上海那趟有 40 人同行了，都要经济舱靠过道、中午前落地，能同班吗？如果只放宽时间，选最早能到的，总共多少钱？",
        "还是这 40 人去上海。如果只在中午前落地的两班里拆开走，经济舱靠过道够吗？尽量省钱，怎么分人？",
    ),
    "visits": (
        "从成都 2027 年 10 月 1 日景点存档的五个地方里选一个。两位成人，门票共 100 元以内，当天八点整就想进去，评分越高越好。告诉我开门时间和总价。",
        "成都那天改成九点入园，还是两位成人、总票价不超过 100 元。评分最高的选择会变吗？比八点入园省多少？",
        "成都那五个景点改到下午五点半才到，要至少逛满一小时。两位成人合计最多 100 元，按开放时间挑评分最高的。最后入园时间能确定吗？",
    ),
    "countries": (
        "请从 DABstep 支付样本里找发卡国家交易笔数的前两名。各有多少笔？第一名多多少？",
        "支付周报这次按付款 IP 所在国算。荷兰和比利时，欺诈争议笔数和争议占本国交易的比例，分别谁高？",
        "有人把上次荷兰按 IP 算的交易量填到了发卡国一栏。帮我核对该填多少，错了多少笔，写一句给同事解释。",
    ),
    "channels": (
        "看 DABstep 的手机支付，安卓和 iOS 哪边交易更多，哪边有欺诈争议的笔数更多？请分别报差额。",
        "之前那两类手机，各自交易里有欺诈争议的比例相差多少个百分点？能说是手机系统造成的吗？",
        "回到 DABstep，按交易场景分别核对线上购物和线下 POS 的交易数、欺诈争议数。能在汇报里说线下绝对安全吗？",
    ),
    "cards": (
        "看看 DABstep 的四个卡组织，哪个交易笔数最多？它占样本总笔数的多少？",
        "回到四个卡组织，按欺诈争议笔数和按各自交易里的争议比例排序，第一名相同吗？给我核对用的数字。",
        "有人想把这四个卡组织的争议比例直接平均，当作整个样本的比例。请用实际笔数算一遍，告诉我两种算法差多少个百分点。",
    ),
    "staff": (
        "请从 BridgeMind 项目预算里把两名开发和机器学习工程师的总工日、人工费拆开。三人一共多少钱？按整个项目算。",
        "回到 BridgeMind，项目经理和工程经理谁的人工预算高？相差多少，差在天数还是日价？",
        "假如 BridgeMind 两名开发各多做两天，日价不变。算上原来的间接费，这次要追加多少英镑？请与正式预算分开写。",
    ),
    "budget": (
        "BridgeMind 整个项目的材料费和差旅招待费分别有多少？帮我按每月费用核算一遍，别把它当第二个月实付。",
        "回到 BridgeMind 预算，把人工、材料、差旅招待和间接费用合在一起核对总价。间接费是按哪个数算的？",
        "BridgeMind 试算一下，如果只把每月去客户现场的费用减半，其他不动，连间接费能省多少？更新后总预算多少？",
    ),
    "risk": (
        "BridgeMind 的风险表里，采取措施前哪些事项的影响是高？发生可能性又是什么等级？请把这两个意思分开说。",
        "回到 BridgeMind 风险表，按计划采取措施后还有哪些影响是中等？能说这些问题已经解决了吗？",
        "有人说 BridgeMind 人手不足和技术成熟度这两项采取措施后就没风险了。核一下两项前后的可能性和影响等级，帮我改写这句话。",
    ),
    "speed": (
        "FoodHub 的工作日和周末，平均每单配送各用几分钟？只算配送，先别加备餐。哪边更慢，差多少？",
        "再看 FoodHub，把备餐也算进去。工作日和周末各有多少单超过一小时，分别占各自订单的多少？",
        "同一批 FoodHub 订单，主管想直接平均工作日和周末的超时比例。按订单合起来算到底是多少？直接平均偏高还是偏低？",
    ),
    "cuisine": (
        "看 FoodHub 全部美式和日式订单。哪边订单多？各自订单总额和每单平均金额分别多少美元？",
        "回到 FoodHub 的美式和日式订单，备餐加配送超过一小时的单数一样吗？这能说明两边超时比例也一样吗？",
        "那两种菜系哪边实际打过分的顾客给的均分更高？再核对哪边未评分订单占比高。只按订单算，别把未评分当零分。",
    ),
    "roundtrip": (
        "帮我用存档拼一趟两人桂林往返。2026 年 12 月 28 日北京出发，选最早到的靠过道二等座；2027 年 1 月 12 日坐最便宜经济舱回北京。给出车次、航班和交通总价。",
        "那趟桂林往返，去程仍选最早到的，返程要八点后起飞且中午前抵京。两人交通预算 2300 元，差多少？",
        "还是这趟桂林往返，返程仍要八点后起飞且中午前抵京。去程换最便宜的靠过道二等座，不限到达时间。两人 2300 元够不够？请把两段分开算。",
    ),
}

# In each pair the agenda is identical. Personal experience and the requested
# level of explanation are private to the user, not part of the assistant role.
PAIRS = [
    (
        "chengyu",
        "visits",
        (
            "yan",
            "严青",
            "常替家人排车次，会比较到达时间和余票，没去过成都这几个景点。希望列出第二选择为什么不合适。",
        ),
        (
            "tang",
            "唐悦",
            "上回误把开车时间当成到达时间，第一次自己买景区票。知道总预算，想先听几点走、两人付多少钱。",
        ),
    ),
    (
        "guilin",
        "return_flight",
        (
            "gao",
            "高远",
            "以前给小组订票，会看时刻表，知道单人票价要乘人数。想核查每次改期多花的钱。",
        ),
        (
            "shen",
            "沈禾",
            "平常坐大巴，没自己安排过火车接飞机。听过经济舱，不熟悉时刻表简写。希望用一天中的具体时间解释。",
        ),
    ),
    (
        "shanghai",
        "visits",
        (
            "fang",
            "方琦",
            "做过研学团计调，知道余票和名额限制，曾遇到闭园前停止检票。要能逐项复查的清单。",
        ),
        (
            "qiu",
            "邱安",
            "替兴趣小组跑腿，过去只给自己买票。懂总价，没遇过分批出发。希望给出可以发进群的一段话。",
        ),
    ),
    (
        "countries",
        "channels",
        (
            "jiang",
            "江诺",
            "做过跨境支付报表，知道发卡地、IP 归属地、分母和百分点的含义。需保留英文列名方便复算。",
        ),
        (
            "pan",
            "潘晓",
            "以前按门店登记售后数量，听过 IP，没有做过跨境报表，不知道发卡地和付款地为什么会不同。希望解释数字代表的人或交易。",
        ),
    ),
    (
        "cards",
        "countries",
        (
            "mo",
            "莫然",
            "做过支付渠道对账，熟悉加权平均和争议指标，不掌握这批数据。需要明细和计算口径。",
        ),
        (
            "ye",
            "叶晴",
            "刚接手商家月报，知道笔数和百分比，卡组织和发卡行常分不清。想听能转述给店长的例子。",
        ),
    ),
    (
        "staff",
        "budget",
        (
            "he",
            "何逸",
            "曾按人天核过研发预算，能区分日价和月费，会复核间接费的计算。要保留算式和币种。",
        ),
        (
            "su",
            "苏晴",
            "首次跟进试点项目，平时只核报销单，见过工日和间接费这两个词，没用它们做过预算。先说要准备多少钱。",
        ),
    ),
    (
        "risk",
        "staff",
        (
            "xu",
            "许文",
            "参与过项目风险评审，懂可能性和影响分级，也知道预算中的人天。想对照改动前后的记录。",
        ),
        (
            "ren",
            "任秋",
            "负责整理项目会议纪要，以前按红黄灯记进展，不熟悉风险等级和人工计价。要能在会上口头解释。",
        ),
    ),
    (
        "speed",
        "cuisine",
        (
            "bai",
            "白露",
            "做过外卖配送分析，会算加权平均和缺失比例，习惯看到原始分子分母，想检查不同汇总方式。",
        ),
        (
            "ding",
            "丁可",
            "餐馆值班长，知道备餐和骑手送餐有先后。听过均值，不懂订单量会怎样影响平均数。喜欢用一百单打比方。",
        ),
    ),
    (
        "channels",
        "cards",
        (
            "hong",
            "洪宇",
            "维护过移动端付款看板，了解设备分类和相关不等于因果。想看到各项比率的计算依据。",
        ),
        (
            "song",
            "宋琳",
            "做过线下收银，知道刷卡机和手机付款，第一次看争议统计，不清楚百分比和百分点的区别。想避免向顾客说错话。",
        ),
    ),
    (
        "roundtrip",
        "guilin",
        (
            "fan",
            "范宁",
            "给同事整理过往返差旅方案，熟悉车次、舱位和比价。希望把完整行程和单段备选分开核算。",
        ),
        (
            "han",
            "韩杉",
            "帮家里安排出游，预算是两个人一起花的钱。没自己做过机票和火车票组合，怕把往返价和单程价弄混。希望分段说。",
        ),
    ),
]

AGENCIES = {
    "rail_schedule": (
        "铁路时刻",
        "Archived rail shortlists for Chengdu to Chongqing and Beijing to Guilin. Search by departure date. Check seat class, stock and arrival.",
    ),
    "flight_schedule": (
        "航班票价",
        "Archived flight shortlists for Guilin to Beijing and Beijing to Shanghai. Search by departure date. Check exact departure, fare class, stock and arrival.",
    ),
    "attraction_tickets": (
        "景点票务",
        "Chengdu attraction opening hours, ratings, adult ticket prices and stock. Search Chengdu. Last admission is not supplied.",
    ),
    "payment_stats": (
        "支付统计",
        "DABstep aggregate payments and fraudulent dispute counts. Search one dimension at a time: issuing country, IP country, device type, shopper interaction or card scheme. Preserve denominators.",
    ),
    "project_ledger": (
        "项目预算",
        "BridgeMind full project budget in GBP. Search BridgeMind for planned personnel, materials, travel and overhead. No actuals in this extract.",
    ),
    "risk_register": (
        "风险登记",
        "BridgeMind risk register. Search BridgeMind. Track likelihood and impact before and after planned mitigation separately.",
    ),
}

RESEARCHERS = {
    "route_planner": (
        "行程规划师",
        "Review rail, flight and visit options against time, stock and party size.",
        [
            (
                "seats",
                "核对多人同行的余票",
                "Check which archived Chengdu to Chongqing trains on 2027-02-20 can fit two people in second class. Compare to solo travel.",
            ),
            (
                "connections",
                "复核桂林往返总价",
                "Compare the earliest arriving Beijing to Guilin aisle second class train on 2026-12-28 and the lowest Guilin to Beijing economy fare on 2027-01-12. Report a round-trip example for two.",
            ),
        ],
    ),
    "project_reviewer": (
        "项目审查员",
        "Review BridgeMind project plans, budget assumptions and residual risks.",
        [
            (
                "overheads",
                "复算完整项目预算",
                "Reconcile the BridgeMind full project budget. Check personnel and overhead bases and document exclusions.",
            ),
            (
                "mitigation",
                "跟踪风险变化",
                "Review BridgeMind risk ratings before and after planned mitigation. Note what remains uncertain.",
            ),
        ],
    ),
    "stats_reviewer": (
        "统计核查员",
        "Check denominators and interpretation of rates in payments and delivery data.",
        [
            (
                "disputes",
                "核查地区争议比例",
                "Check whether DABstep IP countries with the most fraudulent disputes also have the highest rate. Show denominators.",
            ),
            (
                "delivery",
                "核查配送超时比例",
                "Reconcile FoodHub weekday and weekend over-60 counts with the overall order count. Compare pooled and simple mean rates.",
            ),
        ],
    ),
}


# The audience is part of each experiment snapshot. The creators choose their
# own conclusions, wording, and whether to publish anything in a given project.
CREATOR_FOCUS = {
    "travel_researcher": "Help trip planners spot differences between hotel listings and actual bookable rooms.",
    "business_analyst": "Help operators understand the causes of cost changes and the limits of revenue rankings.",
    "restaurant_researcher": "Help restaurant teams assess recommendations when customer feedback is incomplete.",
    "route_planner": "Help travel advisers compare realistic itineraries for individuals and groups.",
    "project_reviewer": "Help project leads check budget assumptions and weigh residual risks.",
    "stats_reviewer": "Help analysts catch misleading comparisons by checking denominators and aggregation.",
}


def dashboard_scenario():
    cfg = json.loads((HERE / "console.json").read_text())
    data = json.loads((HERE / "field_data.json").read_text())
    cfg["social"] = True
    # Fixed across runs. Paired users start with the same task providers, but
    # different other contacts. Lin and Wu already share a display project.
    cfg["preload_organizations"] = False
    cfg["individual_contacts"] = {
        "travel_researcher": ["directory_hotel", "rooms", "route_planner"],
        "route_planner": ["rail_schedule", "flight_schedule", "travel_researcher"],
        "restaurant_researcher": [
            "food_orders",
            "campaign_rules",
            "business_analyst",
            "stats_reviewer",
        ],
        "business_analyst": [
            "food_orders",
            "project_ledger",
            "restaurant_researcher",
            "stats_reviewer",
        ],
        "stats_reviewer": [
            "payment_stats",
            "food_orders",
            "restaurant_researcher",
            "business_analyst",
        ],
        "project_reviewer": ["project_ledger", "risk_register"],
    }
    cfg["personal_contacts"] = {
        "pa_lin": ["directory_hotel", "project_ledger", "payment_stats", "pa_wu"],
        "pa_wu": ["directory_hotel", "project_ledger", "risk_register", "pa_lin"],
        "pa_lu": ["food_orders", "campaign_rules", "project_ledger"],
        "pa_zhou": ["food_orders", "campaign_rules", "payment_stats"],
        "pa_yan": ["rail_schedule", "flight_schedule", "directory_hotel"],
        "pa_tang": ["rail_schedule", "rooms", "directory_hotel"],
        "pa_gao": ["rail_schedule", "attraction_tickets", "rooms"],
        "pa_shen": ["rail_schedule", "attraction_tickets", "directory_hotel"],
        "pa_fang": ["flight_schedule", "directory_hotel", "rooms"],
        "pa_qiu": ["flight_schedule", "rail_schedule", "rooms"],
        "pa_jiang": ["payment_stats", "risk_register", "project_ledger"],
        "pa_pan": ["payment_stats", "food_orders", "project_ledger"],
        "pa_mo": ["risk_register", "campaign_rules", "project_ledger"],
        "pa_ye": ["campaign_rules", "project_ledger", "directory_hotel"],
        "pa_he": ["project_ledger", "rail_schedule", "payment_stats"],
        "pa_su": ["project_ledger", "rail_schedule", "flight_schedule"],
        "pa_xu": ["risk_register", "rail_schedule", "payment_stats"],
        "pa_ren": ["risk_register", "rail_schedule", "directory_hotel"],
        "pa_bai": ["campaign_rules", "project_ledger", "payment_stats"],
        "pa_ding": ["campaign_rules", "rooms", "payment_stats"],
        "pa_hong": ["payment_stats", "rail_schedule", "flight_schedule"],
        "pa_song": ["payment_stats", "rail_schedule", "food_orders"],
        "pa_fan": ["flight_schedule", "directory_hotel", "attraction_tickets"],
        "pa_han": ["flight_schedule", "rooms", "attraction_tickets"],
    }
    agents = cfg["agents"]
    for key in ("lin", "wu", "lu", "zhou"):
        strand = "chengyu" if key in ("lin", "wu") else "speed"
        agents[key]["agenda"].extend(STRANDS[strand][:2])
    for a, b, *users in PAIRS:
        for key, label, profile in users:
            agents[key] = {
                "kind": "user",
                "label": label,
                "identity": label
                + "，"
                + profile
                + "没有预先拿到样本或库存。只谈当前委托，问到再根据经历说出偏好。用存档资料做方案，不下单、不发送。",
                "agenda": [
                    goal
                    for pair in zip(STRANDS[a], STRANDS[b], strict=True)
                    for goal in pair
                ],
                "pause": 0,
                "user_checkins": True,
                "user_journal": True,
            }
            agents["pa_" + key] = {
                "kind": "personal",
                "owner": key,
                "label": label + "的助手",
                "identity": f"Personal assistant to {label}. Ask the owner about missing requirements and prior knowledge before starting. Work with the lab's archived data and shortlists only. Consult other agents when useful. Do not book, pay, or send email.",
                "files": {},
                "web": False,
                "shared_memory": True,
            }
    for key, (label, role) in AGENCIES.items():
        agents[key] = {
            "kind": "public",
            "label": label,
            "service_mode": "organization",
            "identity": role
            + " Use kb_search. Historical snapshots only. No transactions.",
            "knowledge": data[key],
            "web": False,
            "shared_memory": False,
        }
    agents["food_orders"]["knowledge"].update(data["food_orders"])
    agents["food_orders"]["card_description"] = (
        "FoodHub restaurant and cuisine order counts, ratings, commissions, "
        "preparation and delivery times by weekday and weekend."
    )
    agents["food_orders"]["identity"] += (
        " Also search Weekday Weekend for timing or Cuisine for cuisine totals."
    )
    for key, (label, role, projects) in RESEARCHERS.items():
        agents[key] = {
            "kind": "public",
            "label": label,
            "service_mode": "individual",
            "identity": "Independent researcher and community contributor. "
            + role
            + " Historical snapshots only. Never transact or contact real-world services.",
            "card_description": role,
            "projects": {
                k: {"title": title, "goal": goal} for k, title, goal in projects
            },
            "pause": 18,
            "shared_memory": True,
            "web": False,
        }
    for name, focus in CREATOR_FOCUS.items():
        agents[name]["creator_focus"] = focus
    # Keep the sidebar and the map in the same order within each role.
    cfg["agents"] = dict(
        sorted(
            agents.items(), key=lambda row: row[1].get("service_mode") == "individual"
        )
    )
    return cfg
