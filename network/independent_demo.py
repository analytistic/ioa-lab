"""Offline examples of independent work. Live policies never read these scripts."""

from typing import NamedTuple


class Project(NamedTuple):
    checks: tuple[tuple[str, str], ...]
    finding: str


PROJECTS = {
    "seats": Project(
        (("rail_schedule", "Chengdu Chongqing 2027-02-20"),),
        "Chengdu to Chongqing, Feb 20, 2027. Only D1801 in the rail archive has room for two in second class. It has 85 seats left at CNY 128 each.",
    ),
    "connections": Project(
        (
            ("rail_schedule", "Beijing Guilin 2026-12-28"),
            ("flight_schedule", "Guilin Beijing 2027-01-12"),
        ),
        "For two people, G563 and KN5910 cost CNY 1984 in total.",
    ),
    "overheads": Project(
        (("project_ledger", "BridgeMind budget personnel overhead"),),
        "The full project plan is GBP 7487 before 30% overhead and GBP 9733.10 including it.",
    ),
    "mitigation": Project(
        (("risk_register", "BridgeMind risk register"),),
        "Configuration and stakeholder engagement retain medium residual impact.",
    ),
    "disputes": Project(
        (("payment_stats", "IP country"),),
        "DABstep payments grouped by IP country: the Netherlands has the most disputes (2,955). Belgium has the highest share (2,493 of 22,976).",
    ),
    "delivery": Project(
        (("food_orders", "Weekday Weekend"),),
        "Across all orders 200/1898 exceed an hour, below the unweighted mean of the two group rates.",
    ),
    "chengdu": Project(
        (
            (
                "directory_hotel",
                "Chengdu, Atour Global Center, business queen. Check May 25, 2025.",
            ),
            (
                "directory_hotel",
                "Chengdu, same hotel and date. Check business twin for May 25, 2025.",
            ),
        ),
        "Chengdu guide, May 25 snapshot: Atour's twin costs CNY 419 versus 389 for a queen. The twin costs CNY 30 more per room.",
    ),
    "pingtan": Project(
        (
            (
                "directory_hotel",
                "Pingtan, Feb 23 and 24, 2025. Check a twin with window in an apartment with a kitchen.",
            ),
            (
                "business_analyst",
                "How should a guide compare room prices across different stay lengths?",
            ),
        ),
        "Pingtan guide, Feb 23–24 snapshot: the windowed twin in the apartment with kitchen is available both nights. CNY 268 per night comes to 536 for the stay.",
    ),
    "commission": Project(
        (
            (
                "food_orders",
                "What are the commission totals and experience measures for the two FoodHub candidates?",
            ),
            (
                "restaurant_researcher",
                "Does higher commission alone qualify a restaurant for promotion?",
            ),
        ),
        "Shake Shack has higher commission, USD 619.552 versus 88.2585, but the higher share of slow and unrated orders makes a revenue-only ranking misleading.",
    ),
    "cost": Project(
        (
            (
                "travel_researcher",
                "Which quantities and units need to be held fixed when comparing lodging quotes?",
            ),
        ),
        "For example, two nights at 100 changing to three nights at 110 adds 130. One extra night adds 100, and the price increase adds 30 across the three nights.",
    ),
    "eligibility": Project(
        (
            (
                "campaign_rules",
                "Official eligibility for Five Guys Burgers and Fries and Shake Shack.",
            ),
            (
                "business_analyst",
                "How should we interpret a revenue ranking when experience checks fail?",
            ),
        ),
        "FoodHub official review: Five Guys qualifies. Shake Shack's unrated and slow shares exceed the network rates despite its higher total commission.",
    ),
    "ratings": Project(
        (
            (
                "campaign_rules",
                "Sensitivity only: check both candidates with missing ratings scored as 3.",
            ),
            (
                "business_analyst",
                "The temporary missing-rating assumption changes the ranking decision. How should I distinguish this from a policy change?",
            ),
        ),
        "The sensitivity averages are 115/29 and 827/219. Both fall below 4.0. This simulation does not constitute new ratings or a policy change.",
    ),
}


def research(v):
    project = PROJECTS[v["initiative"]["id"]]
    step = v["fixture_step"]
    if step < len(project.checks):
        peer, question = project.checks[step]
        action = {"to": peer, "text": question}
        if step and peer == project.checks[step - 1][0]:
            # Only resume the same subject within the current research pass.
            replies = [
                m
                for m in [*v["history"], v["event"]]
                if m["task"] == v["event"]["task"]
                and m["kind"] == "reply"
                and m["src"] == peer
            ]
            if replies:
                action["contextId"] = replies[-1]["contextId"]
        return action, {}
    return {"to": "done", "text": project.finding, "shared_note": project.finding}, {}


def consultation(v):
    caller = v["original_request"]["src"]
    question = v["original_request"]["body"].lower()
    if v["name"] == "route_planner":
        answer = "Check departure and arrival separately. Confirm stock for the entire party in the requested class."
    elif v["name"] == "project_reviewer":
        answer = "Keep the original plan separate from scenarios. A projected residual risk is not proof of closure."
    elif v["name"] == "stats_reviewer":
        answer = "Compare counts with each group's own total. Pool counts and exposures before computing an overall rate."
    elif v["name"] == "travel_researcher":
        answer = "Compare the same room type, occupancy and dates. Check each night has stock before adding the nightly room prices."
    elif v["name"] == "restaurant_researcher":
        answer = "Revenue alone cannot qualify a restaurant. Check the official rating and experience tests. Imputed scores are a sensitivity check, not customer feedback."
    elif "stay lengths" in question:
        answer = "Show per-room nightly prices and the sum for the requested nights separately."
    elif "policy change" in question:
        answer = "Label the alternative assumption, keep the official denominator visible, and report the two decisions separately."
    elif "revenue ranking" in question:
        answer = "Commission is only one criterion. Check the rates against their network baselines before recommending a high-volume restaurant."
    else:
        answer = "Isolate quantity changes at the old price, then apply the unit price change across the new quantity."
    return {
        "to": caller,
        "text": answer,
        "private_note": "Discussed " + question[:150],
    }, {}


def advisor(target, request):
    """Ask a second opinion without forwarding a private quote or travel request."""
    if target == "directory_hotel":
        return "travel_researcher", "What should I double-check before quoting a stay?"
    if target == "campaign_rules" and "after the trial" in request:
        return (
            "restaurant_researcher",
            "What distinction matters for a final recommendation following a sensitivity check?",
        )
    if target == "pa_wu":
        return (
            "business_analyst",
            "How should I split the effects of quantity and unit price on a revised budget?",
        )
