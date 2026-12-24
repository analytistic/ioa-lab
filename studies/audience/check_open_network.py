"""Local integration test for sample data, actual IoA routing and scripted actions."""

import asyncio
import json
import tempfile
from pathlib import Path

from network.research import lookup
from network.world import World

from . import foodhub
from .open_network import CITIES, HOTEL, WORK, root, vita_samples


def check_catalog(cfg, rows):
    directory = cfg["agents"]["directory_hotel"]["knowledge"]
    rooms = cfg["agents"]["rooms"]["knowledge"]
    payload = json.dumps(cfg, ensure_ascii=False)
    for forbidden in (
        "distraction_reason",
        "product_type",
        "target_product_ids",
        "hotel_type",
        "rubric",
        "user_profile",
        "user_scenario",
        "evaluation_criteria",
        "expected_states",
        "24,670.80",
    ):
        assert forbidden not in payload, forbidden
    count = 0
    for sid, city in CITIES.items():
        found = lookup(directory, city.split()[0])["results"]
        assert len(found) == 4 and all(h["document"] == city for h in found)
        hotels = rows[sid]["environment"]["hotels"]
        for hid, hotel in hotels.items():
            assert sum(hid in h["text"] for h in found) == 1
            hit = lookup(rooms, hid)["results"][0]
            assert hit["text"].startswith(hid + " ")
            for p in hotel["products"]:
                assert (
                    f"{p['date']} {p['room_type']} CNY{p['price']} available={p['quantity']}"
                    in hit["text"]
                )
                assert p["product_id"] not in payload
                count += 1
    assert count == 268


def check_food(cfg):
    agents = cfg["agents"]
    docs = agents["food_orders"]["knowledge"]
    assert docs == foodhub.evidence()
    assert len(lookup(docs, "FoodHub")["results"]) == 3
    assert (
        len(lookup(agents["campaign_rules"]["knowledge"], "eligibility")["results"])
        == 2
    )
    assert all("customer_id" not in x and "order_id" not in x for x in docs.values())
    # Evaluator-only reference. Neither the scenario builder nor a live agent loads it.
    ref = json.loads((root / "longds/reference/task.json").read_text())
    moved = {x["display_name"]: x for x in ref[3]["answer"]["largest_moves"]}
    for name, avg, trial, before, after in [
        ("Five Guys Burgers and Fries", 82 / 18, 115 / 29, "advance", "diagnose"),
        ("Shake Shack", 569 / 133, 827 / 219, "diagnose", "hold"),
    ]:
        row = moved[name + " | American"]
        assert row["avg_rating"] == round(avg, 4)
        assert row["avg_rating_negative"] == round(trial, 4)
        assert (row["decision_first"], row["decision_negative_feedback"]) == (
            before,
            after,
        )


async def smoke(cfg):
    from network.drivers import for_world

    with tempfile.TemporaryDirectory() as tmp, World(Path(tmp) / "test.db", cfg) as w:
        play = for_world(w)

        async def check_view(v):
            if "original_request" in v:
                assert "private_goal" not in v
                if v["role"] == "personal":
                    assert v["files"] == {}
            if v["role"] == "public":
                assert (v["shared_memory"] is None) == (
                    v["service_mode"] == "organization"
                )
                assert "old_quote" not in json.dumps(v)
            return await play(v)

        await w.run(check_view, limit=340)
        assert (
            w.db.execute(
                "select count(*) from tasks where finished=1 and owner not in (select name from nodes)"
            ).fetchone()[0]
            == 16
        )
        for key in ("lin", "wu", "lu", "zhou"):
            requests = w.db.execute(
                "select request from tasks where owner=? order by id", (key,)
            )
            assert [r[0] for r in requests] == cfg["agents"][key]["agenda"]
        assert (
            w.db.execute(
                "select count(*) from tasks where finished=1 and owner in (select name from nodes)"
            ).fetchone()[0]
            == 6
        )
        pairs = [
            (r[0], r[1])
            for r in w.db.execute(
                "select src,dst from inbox where kind='request' and task in (select id from tasks where owner not in (select name from nodes))"
            )
        ]
        assert ("pa_lin", "pa_wu") in pairs and ("pa_wu", "pa_lin") in pairs
        assert pairs.count(("directory_hotel", "rooms")) == 4
        assert pairs.count(("campaign_rules", "food_orders")) == 6
        assert (
            w.db.execute(
                "select count(distinct channel) from inbox where dst='directory_hotel' and kind='request' and src like 'pa_%'"
            ).fetchone()[0]
            == 4
        )
        print(
            "16 user tasks, 6 independent projects, 4 travelers, two-way colleague requests, and 6 restaurant checks passed."
        )


if __name__ == "__main__":
    rows = vita_samples()
    for name in ("work_first", "travel_first"):
        cfg = json.loads((root.parent / "audience" / f"{name}.json").read_text())
        check_catalog(cfg, rows)
        check_food(cfg)
        assert cfg["agents"]["lin"]["agenda"] == (
            [*WORK, HOTEL] if name == "work_first" else [HOTEL, *WORK]
        )
        asyncio.run(smoke(cfg))
