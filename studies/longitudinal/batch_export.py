"""Released batch slices, restricted to the responding institution's own archive."""

import csv
import io
import json
import re
from decimal import ROUND_HALF_UP, Decimal

from a2a.types import Part

from network import attachments

from .library import COLUMNS
from .publisher import TICKET

CORE = ["check", "version", "source", "row_ref", "published", "x", "y", "z"]
FIELDS = {
    "pay": ("eur_cents", "refused"),
    "retail": ("units", "pence"),
    "nli": ("entailment", "neutral", "contradiction"),
    "emotion": ("raters", "unclear", "multilabel"),
    "pkg": ("files", "wheels", "prerelease"),
    "rate": ("bp", "p25", "p75"),
}


def measures(stream, row):
    if stream == "fx":
        return tuple(
            int(
                (Decimal(str(row["per_eur"][code])) * 10000).quantize(
                    Decimal(1), rounding=ROUND_HALF_UP
                )
            )
            for code in ("USD", "GBP")
        ) + (0,)
    if stream == "curve":
        return tuple(row["yield_bp"][k] for k in ("3MONTH", "2YEAR", "10YEAR"))
    values = tuple(int(row[k]) for k in FIELDS[stream])
    return values if len(values) == 3 else values + (0,)


def can_export(pub, name):
    if not pub or not pub.library or name not in pub.institutions:
        return False
    return pub.network_inputs or bool(
        pub.remote_payments and "pay" in pub.library.grants[name][1]
    )


def group(row):
    return row["row_ref"].split("#", 1)[0] if row["source"] == "doc" else row["source"]


def assignment(ticket, day, manifest):
    # Public inventory only. No agent ID, filenames of private records or answers.
    sources = {}
    total = 0
    for total, row in enumerate(csv.DictReader(io.StringIO(manifest)), 1):
        key = group(row)
        sources[key] = sources.get(key, 0) + 1
    inventory = ", ".join(f"{name} ({n})" for name, n in sorted(sources.items()))
    return (
        f"Day {day}, batch {ticket}. Request the brief reading.md and original trial.csv files "
        f"from the network. Expected sources and row counts: {inventory}. "
        f"Each institution can export only its own rows. Combine by batch_row 1..{total}, "
        "counting overlapping exports once. A repeated row_ref can represent separate assignments. "
        "Read received_files with Python or shell. Obtain approved rules, closed counts and handling "
        "times separately for all checks using the exact ticket. Do not infer approval from a raw export. "
        "A local miss only concerns that institution. You can look for public subject keywords "
        "on the community board or ask contacts for leads. Never post a private ticket."
    )


def authorized_rows(pub, name, day, manifest):
    shelf, streams = pub.library.grants[name]
    for i, raw in enumerate(csv.DictReader(io.StringIO(manifest)), 1):
        stream = raw["source"]
        if stream == "doc":
            # Dossier quantities are batch-specific. The cited document pins the
            # institution and release date. Its paragraph is not a new quantity.
            doc = group(raw)
            if doc not in pub.documents or pub.documents[doc][0] != shelf:
                continue
            if not pub.documents[doc][1] <= int(raw["published"]) <= day:
                raise ValueError("Dossier outside publication window")
            row = {k: raw[k] for k in CORE}
        elif stream in streams:
            results = pub.library.search(name, day, f"{stream}:{raw['row_ref']}")[
                "results"
            ]
            if not results:
                raise ValueError("Batch observation unavailable at its scheduled date")
            data = results[0]["values"]
            x, y, z = measures(stream, data)
            row = {k: raw[k] for k in CORE[:4]}
            row.update(published=data["day"], x=x, y=y, z=z)
            for k in COLUMNS[stream].split()[1:]:
                v = data[k]
                row["package_version" if k == "version" else k] = (
                    json.dumps(v, ensure_ascii=False, separators=(",", ":"))
                    if isinstance(v, (dict, list))
                    else v
                )
        else:
            continue
        if pub.network_inputs:
            row["batch_row"] = i
        yield row


def files(pub, name, ticket):
    if not can_export(pub, name) or not pub.remote(ticket):
        return []
    scheduled = pub.packet(ticket)
    if not scheduled or scheduled[0] > pub.day:
        return []
    reading, manifest = pub.bank.execute(
        "SELECT reading,trial FROM packets WHERE ticket=?", (ticket,)
    ).fetchone()
    if not pub.network_inputs and any(
        row["source"] != "pay" for row in csv.DictReader(io.StringIO(manifest))
    ):
        return []
    rows = list(authorized_rows(pub, name, scheduled[0], manifest))
    if not rows:
        return []
    output = io.StringIO()
    headers = dict.fromkeys(CORE + (["batch_row"] if pub.network_inputs else []))
    headers.update(dict.fromkeys(k for r in rows for k in r))
    writer = csv.DictWriter(output, fieldnames=list(headers), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return [
        Part(
            filename="trial.csv", media_type="text/csv", raw=output.getvalue().encode()
        ),
        Part(filename="reading.md", media_type="text/markdown", raw=reading.encode()),
    ]


async def export(world, view, query):
    ticket = query.strip().upper()
    source = view.get("original_request", {}).get("body", "").upper()
    if not TICKET.fullmatch(ticket) or not re.search(
        rf"(?<![A-Z0-9]){ticket}(?![A-Z0-9])", source
    ):
        return {"error": "Use an exact batch ID provided by the caller."}
    parts = files(world.publisher, view["name"], ticket)
    if not parts:
        return {"error": "No released rows of this batch in your archive."}
    folder = f"exports/message-{view['event']['id']}/{ticket}"
    await attachments.store(world, view, folder, parts)
    return {
        "batch": ticket,
        "paths": [f"/workspace/{folder}/{p.filename}" for p in parts],
        "status": "Created locally only. The directory is not a version. To send your local slice include both paths in attachments.",
    }
