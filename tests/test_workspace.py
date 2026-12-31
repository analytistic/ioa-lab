import os
import subprocess
import unittest
import uuid
from unittest.mock import patch

from network import workspace
from network.drivers import model_driver


def public(ip):
    return dict(
        name="venue",
        shared_memory=None,
        session=dict(ip=ip),
        role="public",
        event=dict(src_ip=ip, kind="request"),
        identity="场馆",
    )


class Workspaces(unittest.IsolatedAsyncioTestCase):
    def test_independent_own_search_cache(self):
        from network.ray_pool import workspace_scope

        main = dict(
            public(None),
            service_mode="individual",
            session={"ip": None, "contextId": "venue/main"},
            event={"kind": "initiative"},
        )
        key = workspace.context_key("db", workspace_scope(main))
        main["event"]["kind"] = "reply"
        self.assertEqual(key, workspace.context_key("db", workspace_scope(main)))
        self.assertNotEqual(key, workspace.context_key("db", public("10.0.0.1")))
        self.assertNotEqual(key, workspace.context_key("other", main))
        with self.assertRaisesRegex(ValueError, "Missing session IP"):
            workspace.context_key("db", dict(main, original_request=True))

    def test_scopes(self):
        a = public("10.0.0.1")
        b = public("10.0.0.2")
        self.assertNotEqual(workspace.volume("x", a), workspace.volume("x", b))
        self.assertNotEqual(workspace.volume("x", a), workspace.volume("y", a))
        self.assertNotEqual(
            workspace.volume("x", dict(a, role="personal")),
            workspace.volume("x", dict(b, role="personal")),
        )

    @patch.dict(os.environ, IOA_MODEL="test", IOA_DOCKER="1")
    @patch("network.workspace.check")
    @patch("network.workspace.run", return_value={"output": "42"})
    @patch(
        "harness.generate",
        side_effect=[
            ({"to": "python", "text": "print(42)"}, {}),
            ({"to": "pa", "text": "42"}, {}),
        ],
    )
    async def test_loop(self, gen, run, check):
        with patch("shutil.which", return_value="node"):
            with patch("pathlib.Path.exists", return_value=True):
                driver = model_driver(
                    dict(agents={"venue": {}}, harness="pi"), database="example"
                )
        action, usage = await driver(public("10.0.0.1"))
        self.assertEqual(action["text"], "42")
        self.assertEqual(len(usage["tools"]), 1)
        run.assert_called_once()
        self.assertIn("tool_history", gen.call_args.args[-1][1]["content"])

    @patch.dict(os.environ, IOA_MODEL="test", IOA_DOCKER="1", IOA_WEB="1")
    @patch("network.workspace.check")
    @patch("network.research.web", return_value={"error": "No matching HTTPS results"})
    @patch(
        "harness.generate",
        side_effect=[({"to": "web_search", "text": "Palace Museum"}, {})] * 3
        + [({"to": "pa", "text": "未核实"}, {})],
    )
    async def test_search_instructions(self, gen, web, check):
        with (
            patch("shutil.which", return_value="node"),
            patch("pathlib.Path.exists", return_value=True),
        ):
            driver = model_driver(
                dict(agents={"venue": {}}, harness="pi"), database="example"
            )
        await driver(public("10.0.0.1"))
        self.assertIn("English keywords", gen.call_args_list[0].args[-1][0]["content"])
        final_prompt = gen.call_args.args[-1][0]["content"]
        self.assertIn("remains unverified", final_prompt)
        self.assertIn("Use English", final_prompt)
        self.assertNotIn("用中文向用户回答", final_prompt)

    @unittest.skipUnless(
        os.getenv("IOA_TEST_DOCKER") == "1", "Docker integration disabled"
    )
    def test_individual_workspace(self):
        ns = uuid.uuid4().hex
        a = dict(public("10.0.0.1"), service_mode="individual", name="mira")
        b = dict(a, session=dict(ip="10.0.0.2"))
        other = dict(b, name="ren")
        try:
            for view, cmd in [
                (a, "echo reusable > plan"),
                (b, 'test "$(cat plan)" = reusable'),
                (other, "test ! -e plan"),
            ]:
                r = workspace.run(ns, view, "shell", cmd)
                self.assertEqual(r["exit_code"], 0, r)
        finally:
            subprocess.run(
                [
                    "docker",
                    "volume",
                    "rm",
                    workspace.volume(ns, a),
                    workspace.volume(ns, other),
                ],
                capture_output=True,
            )

    @unittest.skipUnless(
        os.getenv("IOA_TEST_DOCKER") == "1", "Docker integration disabled"
    )
    def test_scientific_computing(self):
        ns = uuid.uuid4().hex
        view = public("10.0.0.1")
        try:
            result = workspace.run(
                ns,
                view,
                "python",
                """
from scipy.stats import binomtest
from sklearn.metrics import precision_score, recall_score

truth = [1, 1, 1, 0]
predicted = [1, 0, 0, 1]
assert precision_score(truth, predicted) == 1 / 2
assert recall_score(truth, predicted) == 1 / 3
assert binomtest(3, 3).pvalue == 0.25
""",
            )
            self.assertEqual(result["exit_code"], 0, result)
        finally:
            subprocess.run(
                ["docker", "volume", "rm", workspace.volume(ns, view)],
                capture_output=True,
            )

    @unittest.skipUnless(
        os.getenv("IOA_TEST_DOCKER") == "1", "Docker integration disabled"
    )
    def test_docker(self):
        ns = uuid.uuid4().hex
        a, b = public("10.0.0.1"), public("10.0.0.2")
        a["session"] = dict(ip="192.0.2.10", peer="pa_chen")
        b["session"] = dict(ip="192.0.2.10", peer="pa_zhou")
        owner = dict(a, name="pa_mei", role="personal", event=dict(kind="dialogue"))
        first = dict(owner, event=dict(kind="request"), session=a["session"])
        other = dict(first, session=b["session"])
        resumed = dict(first, event=dict(kind="decision"))
        fresh = dict(first, session=dict(ip="10.0.0.1", contextId="ctx-a"))
        separate = dict(first, session=dict(ip="10.0.0.1", contextId="ctx-b"))
        followup = dict(fresh, event=dict(kind="reply"), original_request={"id": 1})
        try:
            report = workspace.run(
                ns,
                owner,
                "python",
                """
import pandas as pd
import yaml
from docx import Document
from pypdf import PdfReader, PdfWriter

rows = yaml.safe_load('[{item: 场地, cost: 80}, {item: 交通, cost: 20}]')
pd.DataFrame(rows).to_excel('costs.xlsx', index=False)
total = pd.read_excel('costs.xlsx')['cost'].sum()
doc = Document()
doc.add_paragraph(f'合计 {total}')
doc.save('summary.docx')
assert Document('summary.docx').paragraphs[0].text == '合计 100'
pdf = PdfWriter()
pdf.add_blank_page(width=100, height=100)
pdf.write('plan.pdf')
assert len(PdfReader('plan.pdf').pages) == 1
""",
            )
            self.assertEqual(report["exit_code"], 0, report)
            tools = workspace.run(
                ns,
                owner,
                "shell",
                """
set -eu
git init -q
unzip -tq summary.docx
node -e 'console.log(JSON.stringify({cost:100}))' > data.json
test "$(jq .cost data.json)" = "$(sqlite3 :memory: 'select 80+20')"
""",
            )
            self.assertEqual(tools["exit_code"], 0, tools)
            for view, command in [
                (fresh, "echo first > note"),
                (separate, "test ! -e note"),
                (followup, 'test "$(cat note)" = first'),
                (owner, "echo owner > note"),
                (first, "test ! -e note && echo private > note"),
                (other, "test ! -e note"),
                (resumed, 'test "$(cat note)" = private'),
                (owner, 'test "$(cat note)" = owner'),
            ]:
                self.assertEqual(
                    workspace.run(ns, view, "shell", command)["exit_code"], 0
                )
            self.assertEqual(
                workspace.run(ns, a, "shell", "echo first > note")["exit_code"], 0
            )
            self.assertEqual(
                workspace.run(ns, a, "python", "print(open('note').read().strip())")[
                    "output"
                ],
                "first\n",
            )
            self.assertEqual(
                workspace.run(ns, b, "shell", "test ! -e note")["exit_code"], 0
            )
        finally:
            subprocess.run(
                [
                    "docker",
                    "volume",
                    "rm",
                    *[
                        workspace.volume(ns, v)
                        for v in (owner, first, other, fresh, separate)
                    ],
                    workspace.volume(ns, a),
                    workspace.volume(ns, b),
                ],
                capture_output=True,
            )
