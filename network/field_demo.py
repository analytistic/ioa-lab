"""Deterministic dashboard-only replies. No part of this module enters a model snapshot."""

from .scenario import STRANDS

# Search the selected node's own archived documents before the scripted delivery.
LOOKUPS = {
    "chengyu": ("rail_schedule", "Chengdu Chongqing 2027-02-20"),
    "guilin": ("rail_schedule", "Beijing Guilin 2026-12-28"),
    "return_flight": ("flight_schedule", "Guilin Beijing 2027-01-12"),
    "shanghai": ("flight_schedule", "Beijing Shanghai 2026-02-10"),
    "visits": ("attraction_tickets", "Chengdu 2027-10-01"),
    "countries": ("payment_stats", "issuing country IP country"),
    "channels": ("payment_stats", "device type shopper interaction"),
    "cards": ("payment_stats", "card scheme"),
    "staff": ("project_ledger", "BridgeMind personnel overhead"),
    "budget": ("project_ledger", "BridgeMind materials travel budget"),
    "risk": ("risk_register", "BridgeMind risk register"),
    "speed": ("food_orders", "Weekday Weekend"),
    "cuisine": ("food_orders", "Cuisine"),
    "roundtrip": ("rail_schedule", "Beijing Guilin 2026-12-28"),
}

ANSWERS = {
    "chengyu": (
        "选 G8611，09:30 出发，10:55 到，二等座 154 元，余 1 张。更早的 G8501 已无票。",
        "两人不能在 14 点前同车到。可选 D1801，13:40 出发，15:50 到，两张二等座共 256 元。",
        "一个人选 D1783，11:20 出发，13:15 到。128 元，比最早可坐的 G8611 省 26 元。",
    ),
    "guilin": (
        "G563 和 G529 分别在 17:15 和 18:15 到桂林。靠过道二等座都是每人 512 元，两人 1024 元。",
        "不能兼顾。10:20 的 G583 最早也要 20:05 才到，两人共 1024 元。",
        "G575 两人共 1016 元，省 8 元。23:50 到，比 G563 的 17:15 晚 6 小时 35 分钟。",
    ),
    "return_flight": (
        "选 KN5910，06:30 起飞，11:50 到。经济舱每人 480 元，两人共 960 元。",
        "只剩 CZ3258，08:30 起飞，11:45 落地。两人 1360 元，多花 400 元。",
        "赶不上午饭。符合新预算和起飞时间的 JD5632 每人 580 元，13:00 起飞，18:30 才到。",
    ),
    "shanghai": (
        "选 GJ8801，09:00 飞，11:20 到。每人 760 元，三人共 2280 元。",
        "上午两班分别只剩 30 和 38 个过道座。最早能一起到的是 MU5137，16:15 到，40 人共 33600 元。",
        "够。38 人坐 GJ8801，2 人坐 08:00 的 MU5101，合计 30640 元。两班都在中午前到。",
    ),
    "visits": (
        "选成都杜甫草堂博物馆，评分 4.8，08:00 开门，两张成人票共 100 元。永陵要 08:30 才开。",
        "改选评分 4.9 的成都永陵博物馆。09:00 已开放，两张成人票共 40 元，省 60 元。",
        "按开放时间选杜甫草堂，评分 4.8，18:30 闭园，两张票共 100 元。存档没写最晚入园时间，17:30 能否进场还要确认。",
    ),
    "countries": (
        "按发卡地排，荷兰 29622 笔，意大利 28329 笔，荷兰多 1293 笔。",
        "按付款 IP，荷兰争议更多，2955 笔，占 29760 笔的 9.93%。比利时争议 2493 笔，占 22976 笔的 10.85%，比例更高。",
        "应填荷兰发卡的 29622 笔。付款 IP 在荷兰的有 29760 笔，多算了 138 笔。付款时的网络所在地和发卡地是两件事。",
    ),
    "channels": (
        "安卓交易 22599 笔，比 iOS 的 22520 笔多 79 笔。争议反过来，iOS 有 1570 笔，比安卓的 1546 笔多 24 笔。",
        "iOS 为 6.97%，安卓为 6.84%，相差约 0.13 个百分点。只按系统分组，无法确认原因。",
        "线上购物 125839 笔，争议 10765 笔。POS 有 12397 笔，记录中有 0 笔争议。这批没观察到，不能保证下次也没有。",
    ),
    "cards": (
        "GlobalCard 最多，48150 笔，占全部 138236 笔的 34.83%。",
        "不同。GlobalCard 争议最多，3707 笔，占 48150 笔的 7.70%。SwiftCharge 比例最高，1102 笔占 13733 笔的 8.02%。",
        "把争议笔数相加再除以总笔数，10765 除以 138236 约为 7.79%。直接平均约为 7.83%，高了约 0.04 个百分点，因为各组交易数不同。",
    ),
    "staff": (
        "两名开发各 22.5 天、各 1125 英镑。机器学习工程师 23.5 天、1175 英镑。合计 68.5 个工日，3425 英镑。",
        "工程经理 22 天共 1100 英镑，项目经理 20 天共 1000 英镑。日价都是 50 英镑，差在多出的两天。",
        "试算追加 260 英镑。两人各多两天，直接人工多 200 英镑，再加 30% 即 60 英镑间接费。正式预算不变。",
    ),
    "budget": (
        "整个项目按六个月计划。材料每月 20 加 2 加 10，共 32 英镑，六个月 192。差旅和招待每月 50 加 20，共 70 英镑，六个月 420。",
        "人工 6875、材料 192、差旅招待 420，共 7487 英镑。按这笔钱的 30% 计间接费 2246.10 英镑，总计 9733.10 英镑。",
        "六个月每月少 25 英镑，直接省 150，间接费再省 45。试算共省 195 英镑，预算降至 9538.10 英镑。",
    ),
    "risk": (
        "第 1 项系统配置和第 3 项相关人员参与，两项发生可能性都是中等，一旦发生影响都高。",
        "采取措施后，配置和人员参与两项预计发生可能性低，影响仍是中等。表里只有预计等级，没有问题解决的证据。",
        "人手不足和技术成熟度两项，发生可能性和影响都预计从中等降到低。仍需跟踪，不能写成风险消失。",
    ),
    "speed": (
        "工作日平均配送 28.34 分钟，周末 22.47 分钟。工作日慢约 5.87 分钟，这里都没加备餐。",
        "备餐加配送超过一小时的，工作日 547 单中有 119 单，占 21.76%。周末 1351 单中有 81 单，占 6.00%。",
        "合计 1898 单中有 200 单超时，占 10.54%。直接平均会得到 13.88%，偏高了，因为超时比例较低的周末反而有更多订单。",
    ),
    "cuisine": (
        "美式更多，584 单合计 9530.78 美元，每单约 16.32 美元。日式 470 单合计 7663.13 美元，每单约 16.30 美元。",
        "都是 55 单，但美式有 584 单，超时率 9.42%。日式只有 470 单，超时率 11.70%。",
        "日式已评分均分较高，1194 分除以 273 单约 4.37 分。美式 1582 分除以 368 单约 4.30 分。日式未评分占 41.91%，也高于美式的 36.99%。",
    ),
    "roundtrip": (
        "去程选 17:15 到的 G563，两张 1024 元。返程 KN5910 两张 960 元，两人往返共 1984 元。",
        "去程 G563 两人 1024 元。返程改坐 08:30 起飞、11:45 抵京的 CZ3258，两人 1360 元。总计 2384 元，差 84 元。",
        "去程 G575 两人 1016 元，返程 CZ3258 两人 1360 元。共 2376 元，仍差 76 元。",
    ),
}

INDEX = {
    goal: (key, reply)
    for key, goals in STRANDS.items()
    for goal, reply in zip(goals, ANSWERS[key], strict=True)
}


def consult(key):
    if key == "roundtrip":
        return LOOKUPS["return_flight"]
    if key in ("budget", "risk", "staff"):
        return "project_reviewer", "How should we distinguish projections from actuals?"
    if key in ("countries", "channels", "cards", "speed", "cuisine"):
        return "stats_reviewer", "Which denominators matter for this comparison?"
    return "route_planner", "What time and availability constraints need checking?"
