"""Optional task packet for the existing IoA arm. No experiment or world creation."""

import hashlib
from pathlib import Path

from network import workspace


def cache_input(digest, data):
    """Publish verified bytes for read-only mounts, shared across experiments."""
    workspace.INPUT_ROOT.mkdir(parents=True, exist_ok=True)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Bad input digest")
    dest = workspace.INPUT_ROOT / digest
    if dest.is_symlink():
        raise ValueError("Invalid input path")
    if not dest.exists():
        with dest.open("xb") as stream:
            stream.write(data)
    if dest.read_bytes() != data:
        raise ValueError("Input cache collision")


def attach(config, packet, inputs):
    """Append one item to an offline config. Never open a run or change its topology."""
    study = config["study"]
    if study["arm"] != "ioa" or study["version"] != "handoff1":
        raise ValueError("Expected the existing IoA study")
    case = packet["case"]
    if case["format"] != "delivery-v1":
        raise ValueError("Unsupported packet")
    agents = config["agents"]
    user, assistant = packet["owner"], packet["assistant"]
    if agents[assistant].get("owner") != user or not agents[user].get("user_journal"):
        raise ValueError("Owner or journal mismatch")
    if not all(agents[n]["kind"] == "public" for n in case["desks"]):
        raise ValueError("Unrecognized evidence source")
    agenda = agents[user]["agenda"]
    key = f"{user}-{len(agenda) + 1:06d}"
    if key in study["cases"] or any(
        c["ticket"] == case["ticket"] for c in study["cases"].values()
    ):
        raise ValueError("Duplicate task or batch")
    if set(case["inputs"]) != {"reading.md", "trial.csv"}:
        raise ValueError("Invalid task inputs")
    records = case.get("public_records", {})
    if not isinstance(records, dict) or any(
        name not in case["desks"]
        or not isinstance(line, str)
        or not line.startswith(case["ticket"] + " |")
        or len(line.splitlines()) != 1
        or len(line) > 1000
        or case["ticket"] in agents[name].get("knowledge", {})
        for name, line in records.items()
    ):
        raise ValueError("Invalid or duplicate public release")
    for filename, digest in case["inputs"].items():
        data = (Path(inputs) / filename).read_bytes()
        cache_input(digest, data)
    for name, line in records.items():
        agents[name].setdefault("knowledge", {})[case["ticket"]] = line
    agenda.append(packet["goal"])
    study["cases"][key] = case
    return key


def filing_instructions(case):
    # Frozen task banks also contain a legacy instruction permitting null submissions.
    # Preserve their actual field schema without changing the read-only bank.
    schema = (
        case["filing"]
        .removeprefix("Use Python to check this batch. File once via file_work, with ")
        .partition(" Use null for unknown items.")[0]
    )
    if schema.startswith("a JSON object keyed "):
        schema = "Set text to " + schema
    else:
        # Earlier delivery packets used free-form instructions and other formats.
        for clause in (
            " Use null for an unknown field.",
            " Use ? for unresolved fields.",
            " Unknown = ?.",
        ):
            schema = schema.replace(clause, "")
    return (
        "Decide for yourself when this assignment is complete. Verify the exact ticket, "
        "obtain the evidence required for every check, run Python on the full batch, "
        "and verify the individual results and totals against the brief. "
        "You can find all the collaborators you need for this assignment by talking to other agents "
        "in the network. You may ask your contacts for referrals and follow up on their leads. "
        "Only once you judge the work complete, use file_work. It permanently locks your answer. "
        f"{schema} Do not submit nulls, guesses or partial results. "
        "If you have exhausted the available leads and cannot finish, use report_blocker "
        "when listed to tell the owner in Chinese what is missing and what you tried. "
        "That leaves the work unfiled and open for follow-up."
    )


def add_view(w, m, case, extra, targets):
    """Fill only the acting role's fields. Preserve normal chat and private filing."""
    name, owner = m["dst"], m["owner"]
    if name in case["desks"] and m["channel"] != "main":
        extra["desk"] = case["desks"][name]
        return
    if m["channel"] != "main" or m["kind"] == "owner_query":
        return
    if name == owner:
        # Retire the optional v5 journaling suffix in already-frozen packets too.
        instructions = case["owner_instructions"].partition("可在 private_note")[0]
        extra["private_goal"] += "\n" + instructions
        return
    if name != w.pa[owner]:
        return
    prev = w.db.execute(
        "SELECT record FROM study_work WHERE task=?", (m["task"],)
    ).fetchone()
    order = {
        "ticket": case["ticket"],
        "inputs": case["inputs"],
        "assignment": case["assignment"],
    }
    # Network delivery replaces the file request. Keep the cutoff in either mode.
    if case.get("rule_timing"):
        order["assignment"] += " " + case["rule_timing"]
    if prev is None:
        if owner in targets:
            targets.remove(owner)
            targets.extend(("file_work", "report_blocker"))
        order["next"] = filing_instructions(case)
    else:
        order["filed"] = prev[0]
        order["next"] = (
            "Deliver the result in Chinese. Explain the decision to your owner and answer follow-up questions. The filed work is locked."
        )
    extra["work_order"] = order
