import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from network import research
from sandbox.web import fetch, search, target
from tests.test_workspace import public


class Research(unittest.TestCase):
    @patch("network.workspace.run", return_value={"text": "hello"})
    def test_web_cache_without_quota(self, run):
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "test.db")

            def ask(i):
                v = dict(public("10.0.0.2"), service_mode="individual")
                v["session"]["contextId"] = str(i)
                return research.web(db, v, "web_search", "hello")

            self.assertEqual(ask(0)["text"], "hello")
            self.assertTrue(ask(0)["cached"])
            with ThreadPoolExecutor(6) as pool:
                results = list(pool.map(ask, range(1, 65)))
            self.assertTrue(all(x == {"text": "hello"} for x in results))
            self.assertEqual(run.call_count, 65)
            with patch("network.research.time.time", return_value=time.time() + 1900):
                self.assertNotIn("cached", ask(0))
            run.side_effect = [{"error": "HTTP 429"}, {"text": "retry"}]
            self.assertIn("error", ask(100))
            self.assertEqual(ask(100)["text"], "retry")

    def test_complete_phrase_beats_bag_of_words(self):
        docs = {"A": "Weekly gross sales check | Review cancellations."}
        docs.update({str(i+100): "Weekly check of gross sales" for i in range(8)})
        docs.update({"Z": "Weekly check of sales | Split by gross amount."})
        results = research.lookup(docs, "WEEKLY GROSS SALES CHECK")["results"]
        self.assertEqual(results[0]["document"], "A")
        self.assertEqual(len(results), 4)

    def test_search_terms_match_only_a_visible_line_without_echoing_metadata(self):
        docs = {"手册": "日终对账。每天归集付款记录。"}
        index = {"手册": {docs["手册"]: "Daily close", "次日规则": "Deferred release"}}
        hits = research.lookup(docs, "Daily close", search_terms=index)["results"]
        self.assertEqual(hits, [{"document": "手册", "line": 1, "text": docs["手册"]}])
        self.assertEqual(research.lookup(docs, "Deferred release", search_terms=index)["results"], [])
        other = {"其他手册": docs["手册"]}
        self.assertEqual(research.lookup(other, "Daily close", search_terms=index)["results"], [])

    def test_references(self):
        node = dict(knowledge={"手册": "开门时间 9 点\n闭馆时间 17 点"})
        v = public("10.0.0.2")
        docs = research.references(node, v)
        self.assertEqual(research.lookup(docs, "闭馆")["results"][0]["line"], 2)
        v["role"] = "personal"
        self.assertFalse(research.references(node, v))
        v["event"]["kind"] = "reply"
        v["original_request"] = {}
        self.assertFalse(research.references(node, v))
        del v["original_request"]
        self.assertEqual(research.references(node, v), docs)

    def test_address_policy(self):
        for url in [
            "http://example.org",
            "https://127.0.0.1",
            "https://169.254.169.254",
            "https://host.docker.internal",
            "https://192.168.1.1",
            "https://10.0.0.1",
            "https://[::1]",
            "https://example.org:8443",
        ]:
            with self.assertRaises(ValueError, msg=url):
                target(url)
        with patch(
            "sandbox.web.socket.getaddrinfo",
            return_value=[(0, 0, 0, 0, ("127.0.0.1", 443))],
        ):
            with self.assertRaises(ValueError):
                target("https://example.org")
        with patch("sandbox.web.PinnedHTTPS") as c:
            r = c.return_value.getresponse.return_value
            r.status = 302
            r.getheader.return_value = "https://127.0.0.1/"
            with self.assertRaises(ValueError):
                fetch("https://1.1.1.1")
            self.assertEqual(c.call_count, 1)

    @patch(
        "sandbox.web.fetch",
        return_value=(
            "",
            "<rss><channel><item><link>https://example.org</link><title>Python</title></item></channel></rss>",
        ),
    )
    def test_relevance(self, mock):
        self.assertEqual(search("python")["results"][0]["title"], "Python")
        with self.assertRaises(ValueError):
            search("场馆")
