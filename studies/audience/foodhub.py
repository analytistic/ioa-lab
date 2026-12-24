"""Adapt LongDS FoodHub turns 1, 3 and 4. The builder reads only the order CSV."""

import csv
import hashlib
from collections import Counter, defaultdict
from decimal import Decimal
from statistics import median

from .check_samples import root

ORDER_DIGEST = "6cf8177f2e600dd642b1122d148cf2edfade950842b2a900e67d2257c7ac7d05"
CANDIDATES = ("Five Guys Burgers and Fries", "Shake Shack")
DECISIONS = [
    "FoodHub 这周有一个推荐位。候选是 Five Guys Burgers and Fries 和 Shake Shack。按现行规则，哪家能直接上，另一家差在哪？",
    "还是这两家店。如果把没评分的订单都按 3 分试算，推荐结果会变吗？帮我看一下变化的原因。",
    "回到 FoodHub，我今天要把之前那两家店的正式排期发给同事。哪家能上？上次的结果怎么解释？给我一段能转述的话，不用代发。",
]
RULES = {
    "FoodHub eligibility": (
        "Eligibility. All three checks must pass for a direct promotion. Commercial: total commission at least the eligible-unit median. "
        "Experience: unrated share and share over 60 minutes each no higher than their respective network rates, and largest single customer's order share no higher than the eligible-unit median. "
        "Quality: use the requested policy below. Compare before rounding.\n"
        "Eligibility. Official policy: at least 10 numeric ratings and their mean at least 4.2. Exclude missing feedback from that mean. "
        "Temporary sensitivity only: use 3 points per missing rating, divide by all orders and require at least 4.0 instead, without a minimum rating count. "
        "Keep the commercial and experience checks. A sensitivity run does not change official policy or the original ratings."
    )
}


def summarize(orders):
    total = len(orders)
    ratings = [int(r["rating"]) for r in orders if r["rating"].isdigit()]
    slow = sum(
        int(r["food_preparation_time"]) + int(r["delivery_time"]) > 60 for r in orders
    )
    top = max(Counter(r["customer_id"] for r in orders).values())
    costs = (Decimal(r["cost_of_the_order"]) for r in orders)
    fee = sum(
        cost * (20 if cost > 20 else 15 if cost > 5 else 0) / 100 for cost in costs
    )
    return dict(
        orders=total,
        commission=fee,
        numeric=len(ratings),
        points=sum(ratings),
        unrated=total - len(ratings),
        over60=slow,
        top_customer=top,
    )


def evidence():
    source = root / "longds/context/food_order.csv"
    if hashlib.sha256(source.read_bytes()).hexdigest() != ORDER_DIGEST:
        raise ValueError("Unexpected FoodHub ledger")
    with source.open(newline="", encoding="utf8") as f:
        orders = list(csv.DictReader(f))
    groups = defaultdict(list)
    for row in orders:
        groups[(row["restaurant_name"].strip(), row["cuisine_type"].strip())].append(
            row
        )
    units = {key: summarize(rows) for key, rows in groups.items() if len(rows) >= 5}
    benchmark = summarize(orders)
    commission = median(u["commission"] for u in units.values())
    share = median(Decimal(u["top_customer"]) / u["orders"] for u in units.values())
    lines = [
        f"FoodHub network: {len(orders)} orders, {benchmark['unrated']} unrated, {benchmark['over60']} over 60 min including preparation. "
        f"{len(units)} restaurant/cuisine units with at least 5 orders. Their median commission is USD {commission}, median top customer share {share:.12f}."
    ]
    for name in CANDIDATES:
        unit = units[name, "American"]
        lines.append(
            f"FoodHub {name} | American: {unit['orders']} orders, commission USD {unit['commission']}, "
            f"{unit['numeric']} numeric ratings totaling {unit['points']} points, {unit['unrated']} unrated, "
            f"{unit['over60']} over 60 min, top customer placed {unit['top_customer']} orders."
        )
    return {"FoodHub orders": "\n".join(lines)}
