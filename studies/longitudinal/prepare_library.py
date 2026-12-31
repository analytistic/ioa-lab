"""Augment a frozen, scheduled IoA config with dated holdings. Never open an experiment."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import TemporaryDirectory

from . import build, distribution, library, publisher

SOURCES = build.ROOT / "runs/sources"
# Only repurpose idle specialties. Existing batch custodians retain their IDs.
RENAME = {
    "food": "retail",
    "diversity": "software",
    "venue": "procurement",
    "rail": "markets",
    "air": "venture",
}

# Each row describes one subject, one registry, one methods lab and one writer.
# A document has one home. The lab and writer can consult the published edition.
SHELVES = {
    "payments_e": ("支付受理", "payment processing and fees", "dab-*", "pay"),
    "payments_w": ("支付风控", "payment disputes and fraud", "eba-fraud", "pay"),
    "retail_e": (
        "零售统计",
        "retail volumes and official statistics",
        "nbs-zxfb-*",
        "retail",
    ),
    "retail_w": (
        "消费景气",
        "consumer trends and business conditions",
        "nbs-sjjd-* beige-*",
        "retail",
    ),
    "ledger_e": (
        "财务关账",
        "accounting, assets and supplier payments",
        "ent-finance-accounting* ent-finance-asset* ent-finance-vendors* ent-legal-sales*",
        "",
    ),
    "ledger_w": (
        "经营预算",
        "budgets, expenses and workforce planning",
        "ent-finance-expenses ent-finance-financial* ent-finance-headcount* ent-finance-charitable*",
        "",
    ),
    "procurement_e": (
        "供应商采购",
        "vendor evaluation and purchase orders",
        "ent-procurement-*",
        "",
    ),
    "procurement_w": (
        "合同合规",
        "commercial contracts, privacy and compliance",
        "ent-legal-*",
        "",
    ),
    "evidence_e": (
        "语言推理",
        "inference labels and annotation disagreements",
        "2020.emnlp-*",
        "nli",
    ),
    "evidence_w": (
        "标注研究",
        "rater perspectives and evaluation",
        "2024.naacl-* 2024.emnlp-*",
        "nli emotion",
    ),
    "hri_e": (
        "情绪标注",
        "emotion annotation and multi-label data",
        "2020.acl-*",
        "emotion",
    ),
    "hri_w": (
        "歧义分析",
        "ambiguity and emotion distributions",
        "2024.acl-*",
        "emotion",
    ),
    "software_e": (
        "数值计算",
        "numerical software, NumPy and SciPy releases",
        "numpy-* scipy-*",
        "pkg",
    ),
    "software_w": ("数据编程", "pandas and dataframe compatibility", "pandas-*", "pkg"),
    "risk_e": (
        "基金监管",
        "private fund governance and investor protection",
        "cn-funds",
        "",
    ),
    "risk_w": (
        "回购争议",
        "repurchase disputes and equity transfer",
        "cn-court-qa cn-buyback",
        "",
    ),
    "venture_e": (
        "创投政策",
        "venture investment policy",
        "cn-vc-policy cn-vc-response",
        "",
    ),
    "venture_w": ("创投解读", "venture policy implementation", "cn-vc-brief", ""),
    "markets_e": (
        "货币政策",
        "monetary policy decisions and overnight rates",
        "statement-* implementation-*",
        "rate",
    ),
    "markets_w": (
        "利率汇率",
        "market expectations, yield curves and exchange rates",
        "minutes-*",
        "curve fx",
    ),
}

ROLES = {
    "office": (
        "资料处",
        "registry",
        "Check release dates, report original figures and quote the applicable passages.",
    ),
    "lab": (
        "分析室",
        "methods lab",
        "Analyze the relevant data, reproduce calculations and explain assumptions and limits.",
    ),
    "editor": (
        "观察者",
        "independent analyst",
        "Investigate released sources, ask other agents when useful and decide what merits a public explanation.",
    ),
}


def scope(doc):
    for shelf, (_, _, patterns, _) in SHELVES.items():
        if any(fnmatchcase(doc, p) for p in patterns.split()):
            return shelf
    raise ValueError(f"Unassigned source: {doc}")


def renamed(name):
    topic, sep, rest = name.partition("_")
    return RENAME.get(topic, topic) + sep + rest


def editor_contacts():
    """Seed professional circles from subject areas, independently of task assignments."""
    books = {}
    for topics in (
        {"payments", "retail", "ledger", "procurement"},
        {"evidence", "hri", "software"},
        {"risk", "venture", "markets"},
    ):
        shelves = [s for s in SHELVES if s.rsplit("_", 1)[0] in topics]
        for shelf in shelves:
            books[f"{shelf}_editor"] = [
                f"{shelf}_office",
                f"{shelf}_lab",
                *(f"{other}_editor" for other in shelves if other != shelf),
            ]
    if len(books) != len(SHELVES):
        raise ValueError("Missing subject area for an independent agent")
    return books


def official_posts(agents):
    """Author public service introductions from the catalog, without batch data."""
    posts = {}
    for name, agent in agents.items():
        if agent["kind"] != "public":
            continue
        shelf, role = name.rsplit("_", 1)
        _, _, _, series = SHELVES[shelf]
        intro = f"{agent['label']} · @{name}\n{agent['card_description']} "
        if role == "editor":
            service = (
                "I publish independent analysis of released sources. "
                "Contact me privately for interpretation, comparisons or a second opinion."
            )
        else:
            service = (
                "We verify release dates and original records. "
                if role == "office"
                else "We check methods, assumptions and calculations. "
            )
            if series:
                service += f"Data series include {', '.join(series.split())}. "
            service += (
                "Message us privately for released material, available CSV files "
                "or a check of our local approval records."
            )
        posts[name] = intro + service
    return posts


def configure(cfg):
    agents = cfg["agents"]
    old = {n for n, a in agents.items() if a["kind"] == "public"}
    expected = {f"{s}_{role}" for s in SHELVES for role in ROLES}
    if {renamed(n) for n in old} != expected or len(old) != len(expected):
        raise ValueError("Unexpected public network")
    cfg["agents"] = {renamed(n) if n in old else n: a for n, a in agents.items()}
    cfg["individual_contacts"] = editor_contacts()
    for book in cfg["personal_contacts"].values():
        book[:] = sorted(renamed(n) for n in book)
    for name in sorted(expected):
        shelf, role = name.rsplit("_", 1)
        label, topic, _, _ = SHELVES[shelf]
        suffix, kind, job = ROLES[role]
        agent = cfg["agents"][name]
        agent["label"] = label + suffix
        agent["card_description"] = f"{topic.capitalize()} {kind}."
        agent["identity"] = (
            f"{agent['card_description']} {job} Keep private requests confidential. You may share verified case records in direct replies."
        )
        if role == "editor":
            agent.pop("creator_topic", None)
            agent["creator_focus"] = (
                f"Write independently about {topic}. Check your dated sources. Do not disclose case IDs or private records."
            )
            agent["projects"] = {
                f"{shelf}_{i}": {
                    "title": label + " · " + title,
                    "goal": f"Investigate {topic}. {angle} Use your local library, community discussions or peer contacts as appropriate. Publish only if useful. You may rest.",
                }
                for i, (title, angle) in enumerate(
                    [
                        ("新资料", "Look for new evidence and explain what changed."),
                        (
                            "方法核查",
                            "Check a method or claim against available evidence.",
                        ),
                        (
                            "社区答疑",
                            "Explore a reader question or a common misunderstanding.",
                        ),
                    ]
                )
            }


def read(path):
    return json.loads(path.read_bytes())


def load_documents(db, graph):
    editions = SOURCES / "composed" / graph[:16]
    if read(editions / "summary.json")["version"] != graph:
        raise ValueError("Wrong graph")
    access = read(editions / "access.json")
    index = {(r["doc"], r["id"]): r for r in read(editions / "records.json")}
    added = {
        (r["document"], r["line_in_final_edition"]): index[r["document"], r["id"]]
        for r in read(editions / "calendar.json")
    }
    inserted = 0
    with closing(
        sqlite3.connect(
            (SOURCES / "library/library.sqlite").as_uri() + "?mode=ro", uri=True
        )
    ) as src:
        for doc, title, day in src.execute(
            "SELECT id,title,day FROM documents ORDER BY id"
        ):
            shelf = scope(doc)
            spec = access.get("资料室/" + doc)
            if spec:
                data = (editions / "editions" / spec["file"]).read_bytes()
                if hashlib.sha256(data).hexdigest() != spec["sha256"]:
                    raise ValueError(f"Source changed: {doc}")
                lines = data.decode().split("\n")
                passages = (
                    (i, d, body)
                    for i, (d, body) in enumerate(
                        zip(spec["starts"], lines, strict=True), 1
                    )
                )
            else:
                passages = src.execute(
                    "SELECT seq,?,body FROM passages WHERE doc=? ORDER BY seq",
                    (day, doc),
                )
            db.execute(
                "INSERT INTO documents VALUES (?,?,?,?,?)",
                (shelf, doc, title, day, bool(spec)),
            )
            for n, start, body in passages:
                if not body.strip():
                    continue
                item = added.get((doc, n))
                zh = en = alias = ""
                if item:
                    if item["day"] != start or not (
                        item["addition"] in body or item["english"] in body
                    ):
                        raise ValueError(f"Publication mismatch: {doc}:{n}")
                    zh, en = item["name"].lower(), item["english_name"].lower()
                    alias = " ".join((zh, en, item["addition"], item["english"]))
                    inserted += 1
                if start < day:
                    raise ValueError(f"Premature passage: {doc}:{n}")
                key = db.execute(
                    "INSERT INTO passages VALUES (?,?,?,?,?,?,?)",
                    (shelf, doc, n, start, body, zh, en),
                ).lastrowid
                db.execute(
                    "INSERT INTO lookup(rowid,terms,body) VALUES (?,?,?)",
                    (
                        key,
                        library.search_tokens(zh + " " + en),
                        library.search_tokens(f"{doc} {title} {body} {alias}"),
                    ),
                )
    if inserted != len(index) or inserted != 1350:
        raise ValueError("Missing knowledge passages")


def compile_archive(dest, graph, manifest):
    with closing(sqlite3.connect(dest)) as db, db:
        db.executescript("""
            CREATE TABLE graph(digest);
            CREATE TABLE grants(agent PRIMARY KEY,shelf,streams);
            CREATE TABLE documents(shelf,doc PRIMARY KEY,title,day,edited);
            CREATE TABLE passages(shelf,doc,n,day,body,zh,en,UNIQUE(doc,n));
            CREATE VIRTUAL TABLE lookup USING fts5(terms,body,content='');
            CREATE TABLE observations(series,n,day,body,PRIMARY KEY(series,n)) WITHOUT ROWID;
        """)
        db.execute("INSERT INTO graph VALUES(?)", (graph,))
        for shelf, (_, _, _, series) in SHELVES.items():
            for role in ROLES:
                streams = [] if role == "editor" else series.split()
                db.execute(
                    "INSERT INTO grants VALUES(?,?,?)",
                    (shelf + "_" + role, shelf, json.dumps(streams)),
                )
        load_documents(db, graph)
        for series, fields in library.COLUMNS.items():
            raw = (SOURCES / "timeline/ready" / (series + ".json")).read_bytes()
            if hashlib.sha256(raw).hexdigest() != manifest["sources"][series]:
                raise ValueError(f"Source changed: {series}")

            def rows(raw=raw, fields=fields, series=series):
                for n, row in enumerate(json.loads(raw), 1):
                    if len(row) != len(fields.split()) or not 1 <= row[0] <= 366:
                        raise ValueError(f"Invalid {series}:{n}")
                    yield series, n, row[0], json.dumps(row, separators=(",", ":"))

            db.executemany("INSERT INTO observations VALUES(?,?,?,?)", rows())
        db.execute("CREATE INDEX recent ON observations(series,day,n)")


def inventory(folder, db, bank, cfg):
    cases = Counter()
    with closing(publisher.open_bank(bank)) as tasks:
        for name, n in tasks.execute("""SELECT j.key,count(*) FROM packets p,
                 json_each(p.packet,'$.case.public_records') j GROUP BY j.key"""):
            if name not in cfg["agents"] or cfg["agents"][name]["kind"] != "public":
                raise ValueError(f"Missing batch desk {name}")
            cases[name] = n
    sizes = dict(db.execute("SELECT series,count(*) FROM observations GROUP BY series"))
    with (folder / "documents.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["文档编号", "标题", "资料处", "所属方向", "发布日", "版本", "新增知识点数"]
        )
        for shelf, doc, title, day, edited, additions in db.execute("""
             SELECT d.shelf,d.doc,d.title,d.day,d.edited,sum(p.zh!='')
             FROM documents d JOIN passages p ON d.doc=p.doc GROUP BY d.doc ORDER BY d.shelf,d.day"""):
            writer.writerow(
                [
                    doc,
                    title,
                    shelf + "_office",
                    SHELVES[shelf][0],
                    day,
                    "改写" if edited else "原文",
                    additions,
                ]
            )
    with (folder / "agents.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "智能体ID",
                "节点",
                "类型",
                "职责",
                "可读文档数",
                "其中改写",
                "最早文档发布日",
                "可查数据表",
                "可查数据行数",
                "另有旧版批次记录",
                "文档清单",
            ]
        )
        for name, shelf, streams in db.execute(
            "SELECT * FROM grants ORDER BY shelf,agent"
        ):
            role = name.rsplit("_", 1)[1]
            node = cfg["agents"][name]
            docs = list(
                db.execute(
                    "SELECT doc,day,edited FROM documents WHERE shelf=? ORDER BY day,doc",
                    (shelf,),
                )
            )
            tables = json.loads(streams)
            duty = {
                "office": "维护已发布文件，核对发布日期和原始记录",
                "lab": "复核算法、口径和统计结果，说明适用条件",
                "editor": "独立解读已发布资料，自行决定咨询、发帖或休息",
            }[role]
            writer.writerow(
                [
                    name,
                    node["label"],
                    "独立" if role == "editor" else "机构",
                    duty,
                    len(docs),
                    sum(r[2] for r in docs),
                    min(r[1] for r in docs),
                    " ".join(tables),
                    sum(sizes[s] for s in tables),
                    cases[name],
                    " ".join(r[0] for r in docs),
                ]
            )
    return {
        "public": db.execute("SELECT count(*) FROM grants").fetchone()[0],
        "documents": db.execute("SELECT count(*) FROM documents").fetchone()[0],
        "edited": db.execute("SELECT sum(edited) FROM documents").fetchone()[0],
        "knowledge": db.execute(
            "SELECT count(*) FROM passages WHERE zh!=''"
        ).fetchone()[0],
        "data": sizes,
        "observations": sum(sizes.values()),
        "batch_holders": len(cases),
        "batch_records": sum(cases.values()),
    }


def export(base, manifest_path, output):
    cfg = read(base / "ioa.json")
    calendar = cfg["study"]["calendar"]
    manifest = read(manifest_path)
    if calendar["graph"] != manifest["kg"] or "library" in calendar:
        raise ValueError("Expected the matching original IoA scenario")
    configure(cfg)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as tmp:
        archive = Path(tmp) / "archive.sqlite"
        compile_archive(archive, calendar["graph"], manifest)
        calendar["library"] = distribution.install_bank(archive)
        folder = Path(tmp) / "scenario"
        folder.mkdir()
        with closing(publisher.open_bank(calendar["library"])) as db:
            stats = inventory(folder, db, calendar["bank"], cfg)
        shutil.copyfile(base / "dispatch.csv", folder / "dispatch.csv")
        with (
            (base / "participants.csv").open(encoding="utf-8-sig") as src,
            (folder / "participants.csv").open(
                "w", encoding="utf-8-sig", newline=""
            ) as out,
        ):
            users = csv.reader(src)
            writer = csv.writer(out)
            writer.writerow(next(users))
            for row in users:
                row[-1] = " ".join(cfg["personal_contacts"][row[4]])
                writer.writerow(row)
        (folder / "ioa.json").write_text(
            json.dumps(cfg, ensure_ascii=False, separators=(",", ":"))
        )
        (folder / "inventory.json").write_text(
            json.dumps(stats, ensure_ascii=False, indent=2) + "\n"
        )
        folder.rename(output)
        print(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    export(args.base, args.manifest, args.output)
