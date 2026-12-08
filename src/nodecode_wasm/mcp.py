"""Streamable HTTP JSON-RPC 2.0 MCP client for Nodecode."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from .client import USER_AGENT, _NoRedirectHandler, build_ssl_context, validate_base_url
from .errors import McpError, redact_secrets

DEFAULT_MCP_URL = "https://nodecode.ai/mcp"
MCP_PROTOCOL_VERSION = "2025-03-26"


def _parse_sse_jsonrpc(raw: bytes) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace")
    last_obj: dict[str, Any] | None = None
    data_buf: list[str] = []

    def flush() -> None:
        nonlocal last_obj
        if not data_buf:
            return
        joined = "\n".join(data_buf).strip()
        data_buf.clear()
        if not joined or joined == "[DONE]":
            return
        try:
            obj = json.loads(joined)
            if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                last_obj = obj
        except json.JSONDecodeError:
            pass

    for line in text.splitlines():
        if line == "":
            flush()
        elif line.startswith("data:"):
            val = line[5:]
            if val.startswith(" "):
                val = val[1:]
            data_buf.append(val)
    flush()
    if last_obj is None:
        raise McpError("No JSON-RPC response object found in MCP SSE stream")
    return last_obj


class McpClient:
    """Stateful Streamable HTTP MCP client supporting JSON and SSE responses."""

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        api_key: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.endpoint = validate_base_url(
            endpoint or os.environ.get("NODECODE_MCP_URL") or DEFAULT_MCP_URL,
            label="NODECODE_MCP_URL",
        )
        self.api_key = (api_key if api_key is not None else os.environ.get("NODECODE_API_KEY", "")).strip() or None
        self.timeout = float(timeout)
        self.session_id: str | None = None
        self._next_id = 1
        self._initialized = False
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=build_ssl_context()),
            _NoRedirectHandler(),
        )

    def _post(self, body: dict[str, Any], *, expect_response: bool = True) -> dict[str, Any] | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": USER_AGENT,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid.strip()
                raw = resp.read()
                ctype = (resp.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as err:
            err_body = ""
            try:
                err_body = (err.read() or b"").decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            raise McpError(f"MCP HTTP {err.code}: {redact_secrets(err_body or str(err.reason))}") from err
        except urllib.error.URLError as err:
            raise McpError(f"MCP network error: {redact_secrets(str(err.reason))}") from err

        if not expect_response or not raw.strip():
            return None

        if "text/event-stream" in ctype:
            parsed = _parse_sse_jsonrpc(raw)
        else:
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as exc:
                raise McpError(f"Invalid JSON from MCP endpoint: {exc}") from exc

        if isinstance(parsed, dict) and "error" in parsed and parsed["error"] is not None:
            err_obj = parsed["error"]
            if isinstance(err_obj, dict):
                raise McpError(
                    str(err_obj.get("message") or "MCP RPC error"),
                    rpc_code=err_obj.get("code"),
                    data=err_obj.get("data"),
                )
            raise McpError(str(err_obj))

        return parsed.get("result") if isinstance(parsed, dict) else {"value": parsed}

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            body["params"] = params
        res = self._post(body, expect_response=True)
        return res if isinstance(res, dict) else {}

    def initialize(self) -> dict[str, Any]:
        res = self.rpc(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "nodecode-wasm", "version": "1.0.0"},
            },
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_response=False)
        self._initialized = True
        return res

    def _ensure_initialized(self) -> None:
        if not self._initialized:
            self.initialize()

    def list_tools(self) -> dict[str, Any]:
        self._ensure_initialized()
        return self.rpc("tools/list", {})

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self._ensure_initialized()
        return self.rpc("tools/call", {"name": name, "arguments": arguments or {}})

    def list_resources(self) -> dict[str, Any]:
        self._ensure_initialized()
        return self.rpc("resources/list", {})

    def read_resource(self, uri: str) -> dict[str, Any]:
        self._ensure_initialized()
        return self.rpc("resources/read", {"uri": uri})

    def ping(self) -> dict[str, Any]:
        self._ensure_initialized()
        return self.rpc("ping", {})
