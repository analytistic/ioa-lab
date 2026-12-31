"""Exercise optional adapters against a local Chat Completions stub."""

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from harness import ROOT, generate, parse
from network.models import Profile
from transport import configured


class Stub(BaseHTTPRequestHandler):
    def action(self, request):
        return dict(to="venue", text="测试")

    def log_message(self, *args):
        pass

    def do_POST(self):
        if (
            self.path != "/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer local-test"
        ):
            self.send_error(400)
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.last_request = req
        msg = dict(role="assistant", content=json.dumps(self.action(req)))
        if req.get("stream"):
            parts = [
                dict(index=0, delta=msg, finish_reason=None),
                dict(index=0, delta={}, finish_reason="stop"),
            ]
            data = (
                "".join(
                    "data: " + json.dumps({"choices": [part]}) + "\n\n"
                    for part in parts
                )
                + "data: [DONE]\n\n"
            )
        else:
            data = json.dumps(dict(choices=[dict(finish_reason="stop", message=msg)]))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data.encode())


class Adapters(unittest.TestCase):
    def test_no_untrusted_scope(self):
        self.assertEqual(
            parse('{"to":"a","text":"ok","scope":"*"}'), dict(to="a", text="ok")
        )

    def test_no_endpoint_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(configured())

    def exercise(self, adapter):
        with HTTPServer(("127.0.0.1", 0), Stub) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(
                    os.environ,
                    IOA_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
                    IOA_API_KEY="local-test",
                    NO_PROXY="127.0.0.1",
                    no_proxy="127.0.0.1",
                ):
                    capture = {}
                    action, _ = generate(
                        adapter,
                        "fixture",
                        [
                            dict(role="system", content="Test"),
                            dict(role="user", content="Hello"),
                        ],
                        capture=capture,
                    )
                    self.assertEqual(json.loads(capture["output"]), action)
                    self.assertNotIn("local-test", str(capture))
                    self.assertEqual(action, dict(to="venue", text="测试"))
                    url = os.environ["IOA_BASE_URL"]
                    profile = Profile(
                        "hy4",
                        url,
                        key="local-test",
                        max_tokens=24000,
                        reasoning_effort="no_think",
                    )
                    with patch.dict(
                        os.environ,
                        IOA_API_KEY="unused-key",
                        IOA_BASE_URL="http://127.0.0.1:1",
                    ):
                        generate(
                            adapter,
                            "hy4",
                            [
                                dict(role="system", content="Test"),
                                dict(role="user", content="Hello"),
                            ],
                            capture=capture,
                            profile=profile,
                        )
                    request = server.last_request
                    self.assertEqual(request["max_tokens"], 24000)
                    self.assertEqual(request["reasoning_effort"], "no_think")
                    self.assertEqual(
                        request["response_format"], {"type": "json_object"}
                    )
                    self.assertNotIn("local-test", str(request) + str(capture))
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(
        (ROOT / "node_modules/@earendil-works/pi-agent-core").is_dir(),
        "Pi not installed",
    )
    def test_pi(self):
        self.exercise("pi")

    @unittest.skipUnless((ROOT / ".local/mini/src").is_dir(), "mini not installed")
    def test_mini(self):
        self.exercise("mini")
