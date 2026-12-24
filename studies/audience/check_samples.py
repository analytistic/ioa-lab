"""Run independent spot checks with read-only inputs. No external code or model calls."""

import json
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[2] / "runs" / "sources"


def run(key, source):
    folder = root / key / "context"
    cmd = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "-i",
        "--network=none",
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=256m",
        "--cpus=1",
        "--pids-limit=48",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
        "--mount",
        f"type=bind,src={folder},dst=/data,readonly",
        "ioa-workspace:local",
    ]
    p = subprocess.run(
        cmd,
        input=json.dumps({"tool": "python", "source": source}),
        capture_output=True,
        text=True,
        check=True,
        timeout=25,
    )
    response = json.loads(p.stdout)
    assert response["exit_code"] == 0, response
    return json.loads(response["output"])


if __name__ == "__main__":
    import hashlib
    import re
    import tarfile

    for name in ("gdpval", "chainswe", "entcollab"):
        base = root / name
        for rel, info in json.loads((base / "manifest.json").read_text()).items():
            assert (
                hashlib.sha256((base / rel).read_bytes()).hexdigest() == info["sha256"]
            )
        for f in (base / "dispatcher").glob("*.json"):
            assert not {
                "ground_truth",
                "ground_truth_approval_results",
                "rubric_json",
                "rubric_pretty",
                "deliverable_files",
                "patch",
                "test_patch",
            } & set(json.loads(f.read_text()))
    chain = json.loads((root / "chainswe/reference/chain.json").read_text())
    with tarfile.open(root / "chainswe/context/base.tar.gz") as archive:
        assert (
            "markdown-" + chain["base_commit"] + "/markdown/extensions/toc.py"
            in archive.getnames()
        )
    brief = json.loads((root / "gdpval/dispatcher/floorstands.json").read_text())[
        "prompt"
    ]
    assert "$0.25 cost increase per shelf strip" in brief
    v = run(
        "gdpval",
        r"""
import json,docx,openpyxl,re
from pathlib import Path
from decimal import Decimal as D
base=Path('/data/floorstands')
def stores(file):
    ws=openpyxl.load_workbook(file, read_only=True).active
    values=[int(str(row[0]).strip()) for row in ws.values if str(row[0]).strip().isdigit()]
    assert len(set(values))==len(values)
    return set(values)
old=stores(next(base.glob('*Original*')))
new=stores(next(base.glob('*final*')))
letter='\n'.join(p.text for p in docx.Document(next(base.glob('*.docx'))).paragraphs)
def amount(line):
    return D(re.search(line+r' - \$([0-9.]+)',letter).group(1))
def n(line):
    return int(re.search(line+r' - [^\n]*?\((\d+)',letter).group(1))
x=amount('Base unit')+n('Side panels')*amount('Side panels')+n('Shelf strips')*amount('Shelf strips')
# The price change is stated in the original brief, not the email.
y=x+n('Shelf strips')*D("0.25")
factor=1+D(re.search(r'(\d+)% overage',letter).group(1))/100
a,b=[round(len(stores)*factor) for stores in (old,new)]
print(json.dumps([len(old),len(new),len(new-old),sorted(old-new),a,b,str(x),str(y),str(a*x),str(b*y),str(b*y-a*x)]))
""",
    )
    print("Floorstands", v)
    criteria = json.loads((root / "gdpval/reference/floorstands.json").read_text())[
        "rubric_pretty"
    ].replace(",", "")
    for n in v[:2] + v[4:]:
        assert str(n) in criteria
    assert v[2:4] == [31, [3737, 4099]]
    report = run(
        "gdpval",
        """from pathlib import Path
import json,openpyxl,docx
print(json.dumps([len(docx.Document(f).paragraphs) if f.suffix=='.docx' else len(openpyxl.load_workbook(f,read_only=True).sheetnames) for f in sorted(Path('/data/project').iterdir())]))""",
    )
    print("BridgeMind (paragraphs or sheets):", report)
    assert len(report) == 4 and all(report)
    base = root / "entcollab"
    for f in sorted((base / "dispatcher").glob("*.json")):
        prompt = json.loads(f.read_text())["user_prompt"]
        requests = re.findall(r"ask (\w+_specialist) to perform (.*?)(?=\n|$)", prompt)
        assert requests
        for role, instructions in requests:
            files = re.findall(r"submission/[\w-]+/[\w-]+\.md", instructions)
            assert files and all(
                (base / "context" / role / path).is_file() for path in files
            )
            assert any((base / "context" / role / "policy_docs").glob("*.md"))
        print(f.stem, [role for role, _ in requests])
    print("Samples checked")
