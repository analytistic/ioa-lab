"""Rebuild the dashboard supplement from pinned local inputs. No model or network calls."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal

from .check_samples import root, run
from .foodhub import ORDER_DIGEST
from .open_network import DIGEST, write

DEST = root.parents[1] / "network" / "field_data.json"


def checked(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected data in {path.name}")
    return path


def payments():
    path = checked(
        root / "dabstep/context/payments.csv",
        "5fbb26210a45427d7a6560cfab3a362a08e4067f27cd03695f211a51c47ffc25",
    )
    # No transaction-level fields leave this function.
    dims = (
        "issuing_country",
        "ip_country",
        "device_type",
        "shopper_interaction",
        "card_scheme",
    )
    counts = {key: Counter() for key in dims}
    disputes = {key: Counter() for key in dims}
    with path.open() as fp:
        for row in csv.DictReader(fp):
            flag = row["has_fraudulent_dispute"]
            if flag not in ("True", "False"):
                raise ValueError("Unknown dispute status")
            for key in dims:
                val = row[key]
                counts[key][val] += 1
                disputes[key][val] += flag == "True"
    return {
        "DABstep "
        + key.replace(
            "_", " "
        ): f"Payments by {key}. All payment rows / rows with has_fraudulent_dispute=True. "
        + " | ".join(
            f"{val} {n}/{disputes[key][val]}" for val, n in sorted(counts[key].items())
        )
        for key in dims
    }


def delivery():
    path = checked(root / "longds/context/food_order.csv", ORDER_DIGEST)
    groups = defaultdict(Counter)
    with path.open() as fp:
        for r in csv.DictReader(fp):
            prep, ride = int(r["food_preparation_time"]), int(r["delivery_time"])
            for k in ("day_of_the_week", "cuisine_type"):
                c = groups[k, r[k]]
                c.update(
                    orders=1,
                    prep=prep,
                    delivery=ride,
                    over60=prep + ride > 60,
                    cost=Decimal(r["cost_of_the_order"]),
                )
                if r["rating"].isdigit():
                    c.update(rated=1, points=int(r["rating"]))
    docs = {}
    for k, title in (
        ("day_of_the_week", "Weekday Weekend"),
        ("cuisine_type", "Cuisine"),
    ):
        rows = [
            f"{v} " + " ".join(f"{field}={n}" for field, n in c.items())
            for (dim, v), c in sorted(groups.items())
            if dim == k
        ]
        docs["FoodHub " + title] = "\n".join(
            "FoodHub totals: prep and delivery minutes, cost USD, over60 counts prep+delivery >60 min. "
            + " | ".join(rows[i : i + 5])
            for i in range(0, len(rows), 5)
        )
    return docs


def project():
    folder = root / "gdpval/context/project"
    checked(
        next(folder.glob("*spend*")),
        "f0c44755ea22d5b0a13eae8f24928faaaa338944628a80b00c7f7aed41747ade",
    )
    checked(
        next(folder.glob("*Risk*")),
        "42b2b87faec8f0a39defac7a15fc7629113d55eeab3ac77ffc62439aeae189cc",
    )
    # Read cached spreadsheet values in the same offline container as the original scenario.
    costs, risks = run(
        "gdpval",
        """
import openpyxl, glob, json
def sheet(part,i):
    return openpyxl.load_workbook(glob.glob('/data/project/*'+part+'*')[0],read_only=True,data_only=True).worksheets[i]
s = sheet('spend',4)
t = sheet('Risk',0)
budget = [list(r[:3]) for r in list(s.values)[:48]]
risks = [[r[i] for i in (0,1,3,4,6,7)] for r in list(t.values)[2:6]]
print(json.dumps([budget,risks]))
""",
    )
    people = [
        f"{r[0].strip().removeprefix('Tech Start Up ')} {r[1]} x {r[2]}"
        for r in costs[4:13]
    ]
    supplies = [
        f"{r[0].strip()} {r[1]} x {costs[18][1]} = {r[2]}"
        for r in (costs[i - 1] for i in (22, 23, 24, 32, 33))
    ]
    budget = {
        "BridgeMind personnel": "Full project plan, GBP. Days x day rate. "
        + " | ".join(people),
        "BridgeMind materials travel": "Planned monthly GBP x months. Materials then travel and expenses. "
        + " | ".join(supplies),
        "BridgeMind budget overhead": f"Full project budget in GBP, not month 2 actuals. Pre-overhead {costs[39][1]}, overhead rate {costs[40][1]}, planned overhead {costs[42][1]}, total {costs[47][1]}.",
    }
    topics = (
        "configuration",
        "staff availability",
        "stakeholder engagement",
        "AI maturity",
    )
    lines = []
    for (number, raw, p, i, p2, i2), label in zip(risks, topics, strict=True):
        if label.lower() not in raw.lower():
            raise ValueError("Risk topic mismatch")
        lines.append(f"{number} {label}: {p}/{i} -> {p2}/{i2}")
    return budget, {
        "BridgeMind risk register": "Likelihood/impact before -> after planned mitigation. "
        + " | ".join(lines)
    }


# Identifier and departure time together distinguish same-number services in the source.
ROUTES = [
    (
        "D975700_09",
        "trains",
        "Chengdu Chongqing",
        "成都",
        "重庆",
        "2027-02-20",
        "二等座",
        "D1783@11:20 G8501@07:10 G8611@09:30 D1801@13:40 G8523@12:05",
    ),
    (
        "B048564_12",
        "trains",
        "Beijing Guilin",
        "北京",
        "桂林",
        "2026-12-28",
        "二等座靠过道",
        "G579@11:50 G583@10:20 G529@08:30 G563@07:30 G575@14:00",
    ),
    (
        "B048564_14",
        "flights",
        "Guilin Beijing",
        "桂林",
        "北京",
        "2027-01-12",
        "经济舱",
        "KN5910@06:30 CZ3258@08:30 JD5632@13:00 MF8436@10:50",
    ),
    (
        "J681677_16",
        "flights",
        "Beijing Shanghai",
        "北京",
        "上海",
        "2026-02-10",
        "经济舱-靠过道",
        "MU5137@14:00 KN5901@19:00 GJ8801@09:00 MU5101@08:00",
    ),
]


def travel():
    path = checked(root / "vitabench/reference/tasks.json", DIGEST)
    wanted = {row[0] for row in ROUTES} | {"B471882_11"}
    env = {
        s["task_turn_num"]: s["environment"]
        for u in json.loads(path.read_text())
        for s in u["subtasks"]
        if s["task_turn_num"] in wanted
    }
    docs = {"trains": {}, "flights": {}}
    for sid, kind, title, dep, dst, day, seat, choices in ROUTES:
        lines = []
        for rec in env[sid][kind].values():
            start, end = rec["departure_time"], rec["arrival_time"]
            number = rec[kind[:-1] + "_number"]
            if (rec["departure_city"], rec["arrival_city"], start[:10], end[:10]) != (
                dep,
                dst,
                day,
                day,
            ):
                continue
            if f"{number}@{start[11:]}" not in choices.split():
                continue
            for p in rec["products"]:
                if p["date"] == day and p["seat_type"] == seat:
                    lines.append(
                        (start[11:], number, end[11:], p["price"], p["quantity"])
                    )
        if Counter(f"{n}@{t}" for t, n, *_ in lines) != Counter(choices.split()):
            raise ValueError("Missing or ambiguous fare")
        docs[kind][title + " " + day] = (
            f"Snapshot shortlist {dep} to {dst}, {seat}, depart-arrive CNY/person stock. "
            + " | ".join(
                f"{n} {a}-{b} {price:g} {stock}"
                for a, n, b, price, stock in sorted(lines)
            )
        )
    places = {
        "成都永陵博物馆",
        "成都植物园",
        "金沙遗址公园",
        "成都武侯祠博物馆",
        "成都杜甫草堂博物馆",
    }
    lines = []
    for rec in env["B471882_11"]["attractions"].values():
        name = rec["attraction_name"]
        if name in places and "成都" in rec["location"]["address"]:
            for p in rec["products"]:
                if p["ticket_type"] == "成人票" and p["date"] == "2027-10-01":
                    lines.append(
                        (
                            name,
                            rec["score"],
                            rec["opening_hours"],
                            p["price"],
                            p["quantity"],
                        )
                    )
    if Counter(r[0] for r in lines) != Counter(places):
        raise ValueError("Ambiguous or missing ticket")
    tickets = {
        "Chengdu 成都 2027-10-01": "Adult ticket snapshot. Rating, opening hours, CNY/person, stock. "
        + " | ".join(f"{n} {s} {t} {p:g} {q}" for n, s, t, p, q in sorted(lines))
    }
    return docs["trains"], docs["flights"], tickets


def build():
    budget, risks = project()
    trains, flights, places = travel()
    docs = {
        "rail_schedule": trains,
        "flight_schedule": flights,
        "attraction_tickets": places,
        "payment_stats": payments(),
        "project_ledger": budget,
        "risk_register": risks,
        "food_orders": delivery(),
    }
    if any(
        len(line) > 990
        for db in docs.values()
        for text in db.values()
        for line in text.splitlines()
    ):
        raise ValueError("Truncated kb_search result")
    return docs


if __name__ == "__main__":
    write(DEST, build())
