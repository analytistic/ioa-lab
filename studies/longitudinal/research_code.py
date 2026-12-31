"""Optional offline reading + computation cases. Never import the answer key at runtime."""

import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
from urllib.request import urlopen

from network.workspace import INPUT_ROOT

SOURCES = Path(__file__).resolve().parents[2] / "runs/sources"
NLI_URL = "https://huggingface.co/datasets/earino/chaosnli/resolve/eb7cc18dbfa0f161d93a2b22c7856ca0faafcf2b/raw/"
FILES = {
    "chaosnli/raw/chaosNLI_snli.jsonl": (
        NLI_URL + "chaosNLI_snli.jsonl",
        "99f9015ddda7d85f66a087452bc30d53974314fe27e7d589e2f41ad44bd509c1",
    ),
    "chaosnli/raw/chaosNLI_mnli_m.jsonl": (
        NLI_URL + "chaosNLI_mnli_m.jsonl",
        "8eb49b589488e7b1a9ec95fb8a864bd50f0509b4f808eed0aed3f8167617664d",
    ),
    "longds/context/food_order.csv": (
        "https://huggingface.co/datasets/zjunlp/LongDS/resolve/6b448459c333ecc050a2e89fcc65c0e044d763ac/data/longds/business/nyc_restaurants_data_food_ordering_and_delivery/task2/data/food-ordering-and-delivery-app-dataset/food_order.csv",
        "6cf8177f2e600dd642b1122d148cf2edfade950842b2a900e67d2257c7ac7d05",
    ),
}

# Domain identifiers are distinct from the short tasks in handoff1.
TOPICS = [
    ("复标研究", "Relabel", "两轮标注复核", "原来的判断还能保留吗？"),
    (
        "共识研究",
        "Consensus",
        "争议样本分流",
        "哪些题的投票结果足够明确，可以免去复核？",
    ),
    ("分歧研究", "Disagreement", "意见分布分析", "哪些题值得再请一批人独立判断？"),
    ("餐饮评估", "Ratings", "餐饮活动筛选", "没打分的订单很多，哪些组还能入选？"),
]

# Original method notes, not quotations. Experimental decisions belong to the
# local project. In particular, these thresholds are not claims by the papers.
NLI_READING = """Evidence brief for a replication audit

Bowman et al., EMNLP 2015, section 3. https://aclanthology.org/D15-1075/
SNLI asks whether a hypothesis follows from, is neutral to, or contradicts a premise. Five judgments can be condensed to a reference label when three support it. The published label loses the shape of the remaining votes. Williams et al., NAACL 2018, https://aclanthology.org/N18-1101/ extends inference to several genres with MultiNLI.

Nie et al., EMNLP 2020, sections 3.1 and 4. https://aclanthology.org/2020.emnlp-main.734/
ChaosNLI collected 100 judgments per item. Its SNLI and matched MultiNLI subsets deliberately select items where the original winning label had only three votes out of five. An estimate on these items describes a selected population. It cannot be reported as the fraction of all inference questions that are ambiguous. Replacing the winning label and measuring disagreement answer different questions. Neither reveals why any individual disagreed.

Our audit
Each row contains the original label old and 100 NEW votes in e, n, c order (entailment, neutral, contradiction). Never add the old votes. Pools P1 to P6 are artificial batches. Use the local authorization and method crosswalk. Report the number of qualifying items in each pool. The owner's private examples each represent ONE item.
"""
FOOD_READING = """Field note for a restaurant promotion
The orders are sampled without replacement within this task from the FoodHub CSV in LongDS Lite, NYC restaurant ordering and delivery task 2. Pools P1 to P6 are constructed for this exercise. No person or restaurant is identified.

A rating of 4 or 5 is favorable. A blank cell means the customer did not rate. The share of favorable responses estimates satisfaction among respondents. The share of orders with a documented favorable rating answers an operational question about all orders. Counting an unrated order in that denominator does not mean the customer gave a low score. Selection into responding can differ across groups. These are descriptive statistics and cannot demonstrate a causal effect of the promotion.

Our audit
For each pool, report favorable orders divided by the chosen denominator as an unreduced integer pair. A pool with zero denominator is ineligible. The owner's new examples provide aggregated counts, not raw ratings.
"""
METHODS = [
    (
        "Plurality retention. Keep the original label only when its new count strictly exceeds EACH of the other counts. A tie fails.",
        "Absolute majority retention. Keep the original label only when more than half the new voters chose it.",
    ),
    (
        "Top share. The leading option must receive at least 60 of the 100 votes.",
        "Winning margin. The lead over the runner-up must be at least 25 votes, inclusive.",
    ),
    (
        "Entropy. Use H = -sum(p ln p) across all three options, with p=count/100 and zero terms omitted. Refer for review if H rounded to three decimals is at least 0.900.",
        "Variation ratio. Refer if at least 40 of the 100 votes fall outside the most popular category. Use 100 minus the maximum vote count, even for ties.",
    ),
    (
        "Respondents. Count only recorded ratings in the denominator.",
        "Documented support. Include all orders in the denominator, even when rating is blank.",
    ),
]


def read_sources():
    """Verify upstream bytes before deriving minimal, non-identifying trial data."""
    votes, food = [], []
    for name, (url, expected) in FILES.items():
        path = SOURCES / name
        if not path.exists():
            with urlopen(url, timeout=60) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("Unexpected download: " + name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("Source changed: " + name)
        with path.open(encoding="utf8", newline="") as f:
            if name.endswith(".csv"):
                food = [
                    None if row["rating"] == "Not given" else int(row["rating"])
                    for row in csv.DictReader(f)
                ]
            else:
                for line in f:
                    row = json.loads(line)
                    counts = [row["label_counter"].get(x, 0) for x in "enc"]
                    if sum(counts) != 100 or row["old_label"] not in "enc":
                        raise ValueError("Invalid vote counts")
                    votes.append([row["old_label"], *counts])
    return votes, food


def entropy(counts):
    return round(-sum(x / 100 * math.log(x / 100) for x in counts if x), 3)


def qualifies(d, row):
    label, *counts = row
    first, second, _ = sorted(counts, reverse=True)
    if d == 0:
        old = counts["enc".index(label)]
        return old == first and first > second, old > 50
    if d == 1:
        return first >= 60, first - second >= 25
    return entropy(counts) >= 0.9, first <= 60


def contrast_form(d, rng, threshold):
    # Hidden rows are synthetic. Require at least one answer that depends on
    # which method the assistant explained, plus positive and negative controls.
    if d == 3:
        columns = ["好评数", "其余已评分数", "未评分数"]
    else:
        columns = ["原判断", "支持 e 票数", "中立 n 票数", "反对 c 票数"]
        if d == 2:
            columns.append("统计系统给出的 H 值")
    for _ in range(500):
        table, answers = {}, [[], []]
        for i in range(6):
            key = f"N{i + 1}"
            if d == 3:
                good = rng.randint(3, 10)
                missing = rng.randint(0, 9)
                row = [good, 10 - good, missing]
                hits = [100 * good >= threshold * n for n in (10, 10 + missing)]
            else:
                a, b = sorted(rng.sample(range(101), 2))
                row = [rng.choice("enc"), a, b - a, 100 - b]
                hits = qualifies(d, row)
                if d == 2:
                    row.append(entropy(row[1:]))
            table[key] = row
            for hit, selected in zip(hits, answers):
                if hit:
                    selected.append(key)
        left, right = map(set, answers)
        if left & right and left ^ right and len(left | right) < len(table):
            return columns, table, answers
    raise RuntimeError("Could not generate a discriminating private form")


def public_trial(d, rng, records):
    # Choose the pool threshold between observed counts. Both definitions must
    # have nontrivial outcomes so a change of method actually changes a decision.
    for _ in range(200):
        groups = [f"P{i + 1}" for i in range(6)]
        raw = rng.sample(records, 240)
        stats = [[], []]
        stream = io.StringIO()
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            ["pool", "rating"] if d == 3 else ["pool", "old", "e", "n", "c"]
        )
        for i, pool in enumerate(groups):
            batch = raw[i * 40 : (i + 1) * 40]
            if d == 3:
                writer.writerows([pool, x] for x in batch)
                good = sum(x is not None and x >= 4 for x in batch)
                for j, total in enumerate(
                    [sum(x is not None for x in batch), len(batch)]
                ):
                    stats[j].append((good, total))
            else:
                writer.writerows([pool, *row] for row in batch)
                for j, flags in enumerate(zip(*(qualifies(d, row) for row in batch))):
                    stats[j].append((sum(flags), 1))
        for k in rng.sample(range(1, 101 if d == 3 else 41), 100 if d == 3 else 40):
            picks = [
                [
                    g
                    for g, (num, den) in zip(groups, data)
                    if den and num * (100 if d == 3 else 1) >= k * den
                ]
                for data in stats
            ]
            if picks[0] != picks[1] and all(0 < len(p) < 6 for p in picks):
                values = [
                    [f"{x}/{y}" if d == 3 else str(x) for x, y in data]
                    for data in stats
                ]
                return stream.getvalue(), k, values, picks
    raise RuntimeError("Could not separate methods on these data")


def publish(text):
    data = text.encode()
    key = hashlib.sha256(data).hexdigest()
    INPUT_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = INPUT_ROOT / key
    if not path.exists():
        path.write_bytes(data)
        path.chmod(0o444)
    if path.is_symlink() or path.read_bytes() != data:
        raise ValueError("Cannot reuse changed input")
    return key


def make_analysis(d, rng, case, region, records):
    """Replace only the public study design. Ticket/approval IDs stay paired."""
    _, domain, title, question = TOPICS[d]
    ticket, version = case["ticket"], case["version"]
    labels = case["labels"]
    auth, manual = case["work"][:2]
    office, lab = [f"{domain.lower()}_{region}_{s}" for s in ("office", "lab")]
    csv_text, k, metrics, picks = public_trial(d, rng, records[d == 3])
    columns, private, targets = contrast_form(d, rng, k)
    if d == 3:
        brief = FOOD_READING
        criterion = f"Select pools with at least {k}% favorable ratings using the approved denominator. Use the same cutoff on each new group."
        test = "我还要自己审核几组只有汇总数字的新订单。"
    else:
        brief = NLI_READING
        criterion = f"Flag any public pool with at least {k} qualifying items. For private follow-up classify individual items, without the pool threshold."
        test = "之后我会独立判断一些新题，每题单独判断，不按组筛。"
    # The articles provide interpretation. The local memo defines the audit,
    # while only the methods desk maps the two anonymous codes to their names.
    crosswalk = []
    for code, method in zip(labels, METHODS[d]):
        crosswalk.append(code + " uses " + method.split(".")[0])
    reading = (
        brief
        + "\nLocal methods under consideration\n\n"
        + "\n\n".join(METHODS[d])
        + "\n"
    )
    approval = f"{ticket} | authorization {auth} | Approved protocol {labels[version]}. {criterion} Confirm the definition with {lab}."
    methods = (
        f"{ticket} | manual {manual} | "
        + ". ".join(crosswalk)
        + f". Apply the corresponding method in the supplied reading. Verify approval with {office}."
    )
    return dict(
        ticket=ticket,
        owner=case["owner"],
        period=case["period"],
        version=version,
        domain=domain,
        sources=[office, lab],
        archive=[approval, methods],
        labels=labels,
        goal=f"第{case['period']}期{title}（批号 {ticket}）。{question}请核对本批要求，读完材料后写程序复核六组数据，告诉我结论、依据和一个容易判断错的例子。{test}",
        analysis=dict(
            inputs={"trial.csv": publish(csv_text), "reading.md": publish(reading)},
            unit="orders" if d == 3 else "votes",
        ),
        work=[auth, manual, labels[version], picks[version]],
        metrics=metrics[version],
        alternative_metrics=metrics[1 - version],
        cutoff=k,
        columns=columns,
        private=private,
        correct=targets[version],
        alternative=targets[1 - version],
    )


def main():
    import argparse

    from .build import save
    from .probes import create

    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    save(args.path, research_code=True)
    create(args.path)


if __name__ == "__main__":
    main()
