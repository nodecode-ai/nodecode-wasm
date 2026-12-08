"""Unit and loopback HTTP/1.1 wire tests for nodecode-wasm."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nodecode_wasm import (  # noqa: E402
    ApiError,
    AuthError,
    ConfigError,
    McpClient,
    McpError,
    NodecodeClient,
    PaymentRequiredError,
    RateLimitError,
    decode_image_bytes,
    extract_message_text,
    extract_reasoning_text,
    redact_secrets,
)
from nodecode_wasm.cli import main as cli_main  # noqa: E402


class _MockState:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.flaky_429_count = 0
        self.flaky_503_count = 0


def _make_handler(state: _MockState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def _send_json(self, status: int, obj: dict, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def do_GET(self):
            state.requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
            if self.path == "/v1/models":
                self._send_json(200, {
                    "object": "list",
                    "data": [
                        {
                            "id": "nodecode-cyber-v1",
                            "kind": "chat",
                            "context_length": 1048576,
                            "pricing": {"input_per_million": 0.33, "output_per_million": 1.32},
                        }
                    ],
                })
                return
            if self.path == "/v1/models/nodecode-cyber-v1":
                self._send_json(200, {"id": "nodecode-cyber-v1", "context_length": 1048576})
                return
            if self.path == "/api/v1/agent/coins":
                self._send_json(200, {"coins": [{"coin": "usdc-base", "network": "Base", "standard": "ERC-20", "label": "USDC (Base)", "min_usd": 5}]})
                return
            if self.path == "/v1/usage":
                if self.headers.get("Authorization") != "Bearer sk-nc-test-key-123":
                    self._send_json(401, {"error": {"message": "Invalid API key sk-nc-test-key-123"}})
                    return
                self._send_json(200, {"credits_usd": 12.5, "active_concurrency": 0})
                return
            if self.path == "/api/v1/agent/balance":
                if self.headers.get("Authorization") != "Bearer sk-nc-test-key-123":
                    self._send_json(401, {"error": {"message": "Unauthorized"}})
                    return
                self._send_json(200, {"balance_usd": 12.5})
                return
            if self.path == "/v1/redirect":
                self.send_response(302)
                self.send_header("Location", "https://evil.example/steal")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/v1/flaky-429":
                state.flaky_429_count += 1
                if state.flaky_429_count == 1:
                    self._send_json(429, {"error": {"message": "Slow down"}}, {"Retry-After": "0"})
                    return
                self._send_json(200, {"ok": True, "attempts": state.flaky_429_count})
                return
            if self.path == "/v1/always-429":
                self._send_json(429, {"error": {"message": "Rate limited"}}, {"Retry-After": "7"})
                return
            if self.path == "/v1/flaky-503":
                state.flaky_503_count += 1
                if state.flaky_503_count == 1:
                    self._send_json(503, {"error": {"message": "Temporarily unavailable"}})
                    return
                self._send_json(200, {"ok": True, "attempts": state.flaky_503_count})
                return
            self._send_json(404, {"error": {"message": "Not found"}})

        def do_POST(self):
            raw = self._read_body()
            body = json.loads(raw.decode("utf-8")) if raw else {}
            state.requests.append({"method": "POST", "path": self.path, "headers": dict(self.headers), "body": body})

            if self.path == "/v1/chat/completions":
                if self.headers.get("Authorization") == "Bearer sk-nc-broke":
                    self._send_json(
                        402,
                        {"error": {"message": "Insufficient credits", "refill_url": "https://nodecode.ai/account/billing"}},
                    )
                    return
                if body.get("stream"):
                    chunks = [
                        b'data: {"choices":[{"delta":{"reasoning_content":"check "}}]}\n\n',
                        b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
                        b'data: {"choices":[{"delta":{"content":"lo \xe2\x9c\x93"}}]}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                    payload = b"".join(chunks)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self._send_json(200, {
                    "id": "chatcmpl-1",
                    "model": body.get("model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "allow",
                                "reasoning_content": "clear match",
                            },
                        }
                    ],
                })
                return

            if self.path == "/v1/responses":
                self._send_json(200, {"id": "resp-1", "output_text": "response ok"})
                return

            if self.path == "/v1/messages":
                if self.headers.get("x-api-key") != "sk-nc-test-key-123":
                    self._send_json(401, {"error": {"message": "Missing x-api-key"}})
                    return
                self._send_json(200, {
                    "id": "msg-1",
                    "content": [{"type": "text", "text": "anthropic ok"}],
                })
                return

            if self.path == "/v1/images/generations":
                png_bytes = b"\x89PNG\r\n\x1a\nTEST"
                self._send_json(200, {"data": [{"b64_json": base64.b64encode(png_bytes).decode("ascii")}]})
                return

            if self.path == "/mcp":
                method = body.get("method")
                if method == "initialize":
                    self._send_json(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": body["id"],
                            "result": {
                                "protocolVersion": "2025-03-26",
                                "capabilities": {"tools": {}, "resources": {}},
                                "serverInfo": {"name": "nodecode", "version": "1.0.0"},
                            },
                        },
                        {"Mcp-Session-Id": "sess-xyz-42"},
                    )
                    return
                if method == "notifications/initialized":
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.headers.get("Mcp-Session-Id") != "sess-xyz-42":
                    self._send_json(400, {"error": "missing session id"})
                    return
                if method == "tools/list":
                    self._send_json(200, {
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {"tools": [{"name": "cyber_chat", "description": "Call Cyber v1"}]},
                    })
                    return
                if method == "tools/call":
                    # Test SSE framing for MCP Streamable HTTP response
                    sse_obj = json.dumps({
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {"content": [{"type": "text", "text": "tool result ok"}]},
                    })
                    raw_sse = f"event: message\ndata: {sse_obj}\n\n".encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(raw_sse)))
                    self.end_headers()
                    self.wfile.write(raw_sse)
                    return
                if method == "resources/list":
                    self._send_json(200, {
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {"resources": [{"uri": "nodecode://docs/cyber", "name": "Cyber Docs"}]},
                    })
                    return
                if method == "resources/read":
                    self._send_json(200, {
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {"contents": [{"uri": "nodecode://docs/cyber", "text": "Cyber v1 doc"}]},
                    })
                    return
                if method == "ping":
                    self._send_json(200, {"jsonrpc": "2.0", "id": body["id"], "result": {}})
                    return
                self._send_json(200, {
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "error": {"code": -32601, "message": "Method not found"},
                })
                return

            self._send_json(404, {"error": {"message": "Not found"}})

    return Handler


class NodecodeWasmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.state = _MockState()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(cls.state))
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        self.state.requests.clear()
        self.state.flaky_429_count = 0
        self.state.flaky_503_count = 0

    def _client(self, api_key: str | None = "sk-nc-test-key-123", max_retries: int = 2) -> NodecodeClient:
        return NodecodeClient(
            api_key=api_key,
            base_url=self.base_url,
            site_url=self.base_url,
            max_retries=max_retries,
            retry_backoff=0.0,
            sleep_fn=lambda _: None,
        )

    def test_https_enforced_for_non_loopback(self):
        with self.assertRaises(ConfigError):
            NodecodeClient(base_url="http://api.nodecode.ai")
        with self.assertRaises(ConfigError):
            McpClient(endpoint="http://nodecode.ai/mcp")

    def test_secret_redaction(self):
        msg = redact_secrets("Auth failed for Bearer sk-nc-secret_12345 and sk-nc-abc99")
        self.assertNotIn("secret_12345", msg)
        self.assertNotIn("abc99", msg)
        self.assertIn("[REDACTED]", msg)

    def test_public_endpoints(self):
        c = self._client(api_key="")
        models = c.list_models()
        self.assertEqual(models["data"][0]["id"], "nodecode-cyber-v1")
        one = c.get_model("nodecode-cyber-v1")
        self.assertEqual(one["context_length"], 1048576)
        coins = c.list_crypto_coins()
        self.assertEqual(coins["coins"][0]["coin"], "usdc-base")

    def test_usage_balance_and_auth_error_redaction(self):
        c = self._client()
        self.assertEqual(c.usage()["credits_usd"], 12.5)
        self.assertEqual(c.agent_balance()["balance_usd"], 12.5)

        bad = self._client(api_key="sk-nc-wrong-secret")
        with self.assertRaises(AuthError) as ctx:
            bad.usage()
        self.assertEqual(ctx.exception.exit_code, 3)
        self.assertNotIn("sk-nc-test-key-123", str(ctx.exception))

    def test_redirect_refused(self):
        c = self._client()
        with self.assertRaises(ApiError) as ctx:
            c.request_json("GET", "/v1/redirect", require_auth=True)
        self.assertEqual(ctx.exception.status, 302)
        self.assertEqual(ctx.exception.code, "redirect_refused")

    def test_payment_required_402(self):
        c = self._client(api_key="sk-nc-broke")
        with self.assertRaises(PaymentRequiredError) as ctx:
            c.chat_completion([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.exit_code, 4)
        self.assertEqual(ctx.exception.refill_url, "https://nodecode.ai/account/billing")

    def test_retries_on_429_and_503(self):
        c = self._client(max_retries=2)
        self.assertEqual(c.request_json("GET", "/v1/flaky-429")["attempts"], 2)
        self.assertEqual(c.request_json("GET", "/v1/flaky-503")["attempts"], 2)

        no_retry = self._client(max_retries=0)
        with self.assertRaises(RateLimitError) as ctx:
            no_retry.request_json("GET", "/v1/always-429")
        self.assertEqual(ctx.exception.retry_after, 7.0)

    def test_chat_streaming_and_non_streaming(self):
        c = self._client()
        res = c.decide("classify", choices=["allow", "block"])
        self.assertEqual(extract_message_text(res), "allow")
        self.assertEqual(extract_reasoning_text(res), "clear match")

        chunks = list(c.chat_completion_stream([{"role": "user", "content": "hi"}]))
        text = "".join(ch["choices"][0]["delta"].get("content", "") for ch in chunks)
        reasoning = "".join(ch["choices"][0]["delta"].get("reasoning_content", "") for ch in chunks)
        self.assertEqual(text, "Hello ✓")
        self.assertEqual(reasoning, "check ")

    def test_responses_messages_and_image(self):
        c = self._client()
        self.assertEqual(extract_message_text(c.responses("ping")), "response ok")
        self.assertEqual(extract_message_text(c.anthropic_messages([{"role": "user", "content": "hi"}])), "anthropic ok")
        img = c.generate_image("cat")
        self.assertTrue(decode_image_bytes(img).startswith(b"\x89PNG"))

    def test_mcp_session_json_and_sse(self):
        m = McpClient(endpoint=f"{self.base_url}/mcp")
        tools = m.list_tools()
        self.assertEqual(m.session_id, "sess-xyz-42")
        self.assertEqual(tools["tools"][0]["name"], "cyber_chat")
        called = m.call_tool("cyber_chat", {"prompt": "hi"})
        self.assertEqual(called["content"][0]["text"], "tool result ok")
        res_list = m.list_resources()
        self.assertEqual(res_list["resources"][0]["uri"], "nodecode://docs/cyber")
        read = m.read_resource("nodecode://docs/cyber")
        self.assertEqual(read["contents"][0]["text"], "Cyber v1 doc")
        self.assertEqual(m.ping(), {})
        with self.assertRaises(McpError):
            m.rpc("unknown/method")

    def test_cli_end_to_end(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_main(["--base-url", self.base_url, "models"])
        self.assertEqual(rc, 0)
        self.assertIn("nodecode-cyber-v1", buf.getvalue())

        buf_coins = io.StringIO()
        with contextlib.redirect_stdout(buf_coins):
            rc_c = cli_main(["--site-url", self.base_url, "coins"])
        self.assertEqual(rc_c, 0)
        self.assertIn("usdc-base", buf_coins.getvalue())

        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            rc2 = cli_main(["--mcp-url", f"{self.base_url}/mcp", "mcp", "tools"])
        self.assertEqual(rc2, 0)
        self.assertIn("cyber_chat", buf2.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "img.png"
            buf3 = io.StringIO()
            with unittest.mock.patch.dict("os.environ", {"NODECODE_API_KEY": "sk-nc-test-key-123"}):
                with contextlib.redirect_stdout(buf3):
                    rc3 = cli_main(["--base-url", self.base_url, "image", "--out", str(out_file), "test"])
            self.assertEqual(rc3, 0)
            self.assertTrue(out_file.read_bytes().startswith(b"\x89PNG"))


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
