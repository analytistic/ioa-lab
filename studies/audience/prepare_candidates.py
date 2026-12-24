"""Download pinned public task assets, keeping all evaluation artifacts outside context."""

import hashlib
import json
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import quote

import duckdb

root = Path(__file__).resolve().parents[2] / "runs" / "sources"


def dataset(key, repo, rev, files):
    base = root / key
    previous = base / "manifest.json"
    manifest = json.loads(previous.read_text()) if previous.exists() else {}
    for remote, local in files.items():
        dst = base / local
        dst.parent.mkdir(exist_ok=True, parents=True)
        url = (
            remote
            if remote.startswith("https://codeload.github.com/")
            else "https://huggingface.co/datasets/"
            + repo
            + "/resolve/"
            + rev
            + "/"
            + quote(remote)
        )
        if local in manifest and dst.exists():
            if (
                manifest[local]["source"] != url
                or hashlib.sha256(dst.read_bytes()).hexdigest()
                != manifest[local]["sha256"]
            ):
                raise ValueError(f"Unexpected source or content for {dst}")
        if not dst.exists():
            tmp = dst.with_suffix(dst.suffix + ".part")
            subprocess.run(
                [
                    "curl",
                    "-fsSL",
                    "--retry",
                    "1",
                    "--max-time",
                    "45",
                    url,
                    "-o",
                    str(tmp),
                ],
                check=True,
            )
            tmp.replace(dst)
        manifest[local] = dict(
            source=url, sha256=hashlib.sha256(dst.read_bytes()).hexdigest()
        )
    save(base / "manifest.json", manifest)


def save(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def table(key, repo, rev, fn):
    files = {"README.md": "reference/README.md", "data/" + fn: "reference/" + fn}
    dataset(key, repo, rev, files)
    return duckdb.read_parquet(str(root / key / "reference" / fn)), files


def extract_orders():
    spec = ("gdpval", "openai/gdpval", "11e7900cdcac61bc4daf59e65feb238acda98fbf")
    records, files = table(*spec, "train-00000-of-00001.parquet")
    for k, tid in [
        ("floorstands", "c3525d4d-2012-45df-853e-2d2a0e902991"),
        ("project", "3c19c6d1-672c-467a-8437-6fe21afb8eae"),
    ]:
        (row,) = records.filter(f"task_id='{tid}'").fetchall()
        task = dict(zip(records.columns, row))
        save(
            root / spec[0] / "dispatcher" / (k + ".json"),
            {
                x: task[x]
                for x in ["task_id", "occupation", "prompt", "reference_files"]
            },
        )
        save(
            root / spec[0] / "reference" / (k + ".json"),
            {
                x: task[x]
                for x in [
                    "task_id",
                    "rubric_pretty",
                    "rubric_json",
                    "deliverable_files",
                ]
            },
        )
        for field, where in [
            ("reference_files", "context"),
            ("deliverable_files", "reference"),
        ]:
            for f in task[field]:
                files[f] = f"{where}/{k}/" + Path(f).name
    dataset(*spec, files)


def extract_chain():
    spec = ("chainswe", "C-lister/ChainSWE", "dcaa484eca5b38caca71420712b1b194c1235d6e")
    records, files = table(*spec, "len_3.parquet")
    (row,) = records.filter(
        "continuous_id='Python-Markdown_markdown_20191126_66a34ecdda17a170'"
    ).fetchall()
    task = dict(zip(records.columns, row))
    if (
        task["repo"] != "Python-Markdown/markdown"
        or task["base_commit"] != "66517465786b90ccb7fcffeef7996b593374d889"
    ):
        raise ValueError("Unexpected source revision")
    files[
        "https://codeload.github.com/Python-Markdown/markdown/tar.gz/"
        + task["base_commit"]
    ] = "context/base.tar.gz"
    dataset(*spec, files)
    for i, bug in enumerate(task.pop("bug_fixes"), 1):
        save(
            root / "chainswe/dispatcher" / f"{i:02d}.json",
            {k: bug[k] for k in ["swebench_instance_id", "problem_statement"]},
        )
    save(root / "chainswe/reference/chain.json", task)


def extract_team():
    spec = (
        "entcollab",
        "Kirito-Lab/EntCollabBench",
        "df95c87317863d507f229df190b2c0a29c4e4afc",
    )
    files = [
        "README.md",
        "approval_multi_task_20.json",
        "mcp_multi_tasks_40.json",
        "seed.zip",
        "local_data.zip",
    ]
    dataset(*spec, {x: "reference/" + x for x in files})
    base = root / "entcollab"
    (t,) = [
        v
        for v in json.loads(
            (base / "reference/approval_multi_task_20.json").read_text()
        )
        if v["task_id"] == "appr_multi_2"
    ]
    for i, r in enumerate(t["sub_task_list"], 1):
        save(
            base / "dispatcher" / f"{i:02d}.json",
            {k: r[k] for k in ["sub_task_id", "beginning_agent", "user_prompt"]},
        )
    with zipfile.ZipFile(base / "reference/local_data.zip") as z:
        for path in z.namelist():
            if (
                ("/submission/MT-0003/" in path or "/policy_docs/" in path)
                and path.endswith(".md")
                and path.startswith("local_data/")
                and ".." not in Path(path).parts
            ):
                dst = base / "context" / Path(path).relative_to("local_data")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(z.read(path))


if __name__ == "__main__":
    extract_chain()
    extract_team()
    extract_orders()
