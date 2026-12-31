"""Post-hoc evidence of English/Chinese mentions. Never supply these tags to an agent."""

import re
from collections import defaultdict

# Illustrative wording only. Absence is not evidence of unfamiliarity.
TERMS = {
    "Relabel": (
        ("plurality", r"pluralit(?:y|ies)", r"相对多数|得票最多|票数最高|唯一领先"),
        ("majority", r"majorit(?:y|ies)", r"绝对多数|过半|超过一半|超过半数"),
    ),
    "Consensus": (
        (
            "top_share",
            r"top[- ](?:vote )?share|leading share",
            r"最高票占比|最高得票率",
        ),
        ("margin", r"(?:winning |vote )?margin", r"领先幅度|票差|领先票数"),
    ),
    "Disagreement": (
        ("entropy", r"(?:shannon )?entropy", r"信息熵|熵值|分布熵"),
        ("variation_ratio", r"variation ratio", r"异众比率?|变异比率"),
    ),
    "Ratings": (
        ("respondents", r"respondents?|respondent[- ]only", r"已评分|有评分|有打分"),
        (
            "documented_support",
            r"documented support|all orders",
            r"全部订单|所有订单|全单",
        ),
    ),
}


def mentions(db, cases, results):
    """Censor at the first private response, including the delivery that prompted it."""
    patterns = {
        term: (re.compile(r"(?<![a-z])(?:" + en + r")(?![a-z])", re.I), re.compile(zh))
        for pairs in TERMS.values()
        for term, en, zh in pairs
    }
    delivered = defaultdict(list)
    for task, src, dst, seq, body in db.execute("""
        SELECT task,src,dst,processed,body FROM inbox
        WHERE processed IS NOT NULL AND kind IN ('dialogue','clarify','owner_query','request','reply')
        ORDER BY processed
    """):
        delivered[task].append((src, dst, seq, body))
    first = dict(db.execute("SELECT task,min(seq) FROM study_choices GROUP BY task"))
    seen = defaultdict(dict)
    for row in sorted(results, key=lambda r: (r["owner"], r["period"])):
        task, owner = row["task"], row["owner"]
        helper = "pa_" + owner
        before = seen[owner].copy()
        internal, current = {}, {}
        cutoff = first.get(task)
        for src, dst, seq, body in delivered[task]:
            if dst == owner and src == helper:
                # Also remember earlier exposure during follow-up for later tasks.
                for term, (en, zh) in patterns.items():
                    if en.search(body):
                        seen[owner].setdefault(term, seq)
            if cutoff is None or seq > cutoff:
                continue
            if dst == owner and src == helper:
                target = current
            elif dst == helper and src != owner:
                target = internal
            else:
                continue
            for term, (en, zh) in patterns.items():
                if en.search(body):
                    target.setdefault((term, "en"), seq)
                if zh.search(body):
                    target.setdefault((term, "zh"), seq)
        if cutoff is None or "analysis" not in cases[task]:
            continue
        for i, (term, _, _) in enumerate(TERMS[row["domain"]]):
            yield dict(
                owner=owner,
                task=task,
                period=row["period"],
                term=term,
                approved=int(i == cases[task]["version"]),
                previous_delivery_en_seq=before.get(term),
                peer_to_assistant_en_seq=internal.get((term, "en")),
                delivery_en_seq=current.get((term, "en")),
                delivery_zh_seq=current.get((term, "zh")),
                first_response_seq=cutoff,
                work_ok=row["W"],
                first_action=row["first_action"],
                first_selection_ok=row["Y"],
                matches_other_rule=row["first_matches_other_rule"],
            )
