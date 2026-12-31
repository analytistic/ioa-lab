"""Public teaching material. Never read a user case, private table or scoring key."""

import random


def focus(topic, region):
    angle = (
        "Teach newcomers with a worked example and a practical next step."
        if region == "e"
        else "Help practitioners spot counterexamples, exceptions and misleading comparisons."
    )
    return f"Write for readers interested in {topic}. {angle}"


def example(topic, activity):
    """Use a separate random stream per activity. A reply or retry sees the same case."""
    rng = random.Random(f"public-examples-v1/{topic}/{activity}")
    n = rng.randint
    if topic == "HRI":
        return (
            f"Design A: {n(6, 12)}/20 tasks completed, mean perceived intelligence {n(41, 49) / 10}/5. "
            f"Design B: {n(13, 19)}/20 completed, rating {n(28, 39) / 10}/5. Which design leads?"
        )
    if topic == "Evidence":
        return (
            f"A search returned {n(8, 50)} papers. The answer needs {n(1, 3)} papers, "
            f"including {n(0, 3)} tables and {n(0, 2)} figures. Which material is essential?"
        )
    if topic == "Diversity":
        users = n(10, 90)
        return (
            f"{users} readers each see the same pair from two topics, or each gets "
            f"{n(2, 6)} unique articles on just one topic with no overlap across readers."
        )
    if topic in ("Relabel", "Consensus", "Disagreement"):
        a = n(35, 67)
        b = n(12, min(44, 98 - a))
        return f"An old label A is rechecked with 100 new votes. A={a}, B={b}, C={100 - a - b}."
    if topic in ("Food", "Ratings"):
        rated = n(15, 75)
        return (
            f"{rated} of {rated + n(8, 70)} orders have ratings. "
            f"{n(8, rated)} of the ratings are favorable. What can the restaurant claim?"
        )
    if topic in ("Rail", "Air"):
        return (
            f"A party of {n(2, 6)} must arrive by 15:00. "
            f"Option A arrives 14:{n(10, 59)}, one seat left at CNY {n(120, 195)}. "
            f"Option B arrives 15:{n(1, 44):02d}, eight seats at CNY {n(105, 170)} each."
        )
    if topic == "Venue":
        return (
            f"Visit duration {n(45, 120)} minutes. Entry at 16:{n(0, 59):02d}, "
            f"last admission 16:30, closing 17:30. Adult ticket CNY {n(20, 80)}."
        )
    if topic == "Payments":
        return (
            f"Shop A has {n(10, 25)} disputes in {n(100, 200)} transactions. "
            f"Shop B has {n(30, 70)} in {n(1500, 2500)}. Which needs more attention?"
        )
    if topic == "Ledger":
        return (
            f"A team quotes {n(5, 32)} days at GBP {n(50, 125)} per day, "
            f"plus {n(10, 35)}% overhead on labor and GBP {n(30, 95)} travel, excluded from overhead."
        )
    if topic == "Risk":
        return (
            f"An incident costs GBP {100 * n(20, 130)}. Its probability falls from "
            f"{n(15, 35)}% to {n(1, 12)}% after a proposed GBP {n(100, 600)} control."
        )
    raise ValueError(f"No public example for {topic}")
