"""Zero-dependency HTTP/TLS client for the Nodecode inference API."""

from __future__ import annotations

import base64
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator

from .errors import (
    ApiError,
    AuthError,
    ConfigError,
    PaymentRequiredError,
    RateLimitError,
    redact_secrets,
)

DEFAULT_API_URL = "https://api.nodecode.ai"
DEFAULT_SITE_URL = "https://nodecode.ai"
DEFAULT_MODEL = "nodecode-cyber-v1"
DEFAULT_DECIDE_MODEL = "nodecode-decide-v1"
DEFAULT_IMAGE_MODEL = "nodecode-image-v1"
USER_AGENT = "nodecode-wasm/1.0.0"

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so API keys are never forwarded cross-origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"Refused HTTP {code} redirect to preserve credentials",
            headers,
            fp,
        )


def validate_base_url(url: str, *, label: str = "URL") -> str:
    """Ensure HTTPS is used for all non-loopback hosts."""
    cleaned = url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ConfigError(f"Invalid {label}: {url!r}")
    if parsed.scheme == "http" and parsed.hostname.lower() not in _LOOPBACK_HOSTS:
        raise ConfigError(
            f"Refusing insecure http:// {label} for non-loopback host {parsed.hostname!r}; use https://"
        )
    return cleaned


def build_ssl_context() -> ssl.SSLContext:
    """Build a verified TLS context respecting WASIX/OpenSSL CA env vars."""
    cafile = os.environ.get("SSL_CERT_FILE")
    capath = os.environ.get("SSL_CERT_DIR")
    if cafile and not os.path.isfile(cafile):
        cafile = None
    if capath and not os.path.isdir(capath):
        capath = None
    return ssl.create_default_context(cafile=cafile, capath=capath)


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        secs = float(value.strip())
        return secs if secs >= 0 else None
    except ValueError:
        return None


def _extract_error_payload(raw_bytes: bytes) -> tuple[str, str | None, str | None, Any]:
    text = raw_bytes.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text) if text else {}
    except json.JSONDecodeError:
        return (text or "Empty error response"), None, None, text

    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or data.get("message") or text)
            code = err.get("code") or err.get("type")
            refill = err.get("refill_url") or data.get("refill_url")
            return msg, (str(code) if code is not None else None), (str(refill) if refill else None), data
        msg = str(data.get("message") or data.get("detail") or err or text)
        refill = data.get("refill_url")
        return msg, None, (str(refill) if refill else None), data
    return text, None, None, data


def extract_message_text(response: dict[str, Any]) -> str:
    """Extract assistant text from a chat completion, responses, or Anthropic messages payload."""
    choices = response.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] or {}
        msg = first.get("message") or first.get("delta") or {}
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            return "".join(parts)

    if isinstance(response.get("output_text"), str):
        return response["output_text"]

    output = response.get("output")
    if isinstance(output, list):
        parts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            for block in item.get("content") or []:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
        if parts:
            return "".join(parts)

    content_blocks = response.get("content")
    if isinstance(content_blocks, list):
        parts = [
            b.get("text", "")
            for b in content_blocks
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        if parts:
            return "".join(parts)

    return ""


def extract_reasoning_text(response: dict[str, Any]) -> str:
    """Extract optional reasoning content from a chat completion payload."""
    choices = response.get("choices")
    if isinstance(choices, list) and choices:
        msg = (choices[0] or {}).get("message") or {}
        for key in ("reasoning_content", "reasoning"):
            val = msg.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


def decode_image_bytes(response: dict[str, Any], index: int = 0) -> bytes:
    """Decode base64 image bytes from a /v1/images/generations response."""
    items = response.get("data")
    if not isinstance(items, list) or index < 0 or index >= len(items):
        raise ApiError("Image response contains no data items", body=response)
    b64 = items[index].get("b64_json")
    if not isinstance(b64, str) or not b64:
        raise ApiError("Image response item missing b64_json payload", body=response)
    try:
        return base64.b64decode(b64, validate=True)
    except Exception as exc:
        raise ApiError(f"Failed to decode base64 image payload: {exc}") from exc


class NodecodeClient:
    """Zero-dependency client for the Nodecode inference API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        site_url: str | None = None,
        timeout: float = 120.0,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("NODECODE_API_KEY", "")).strip() or None
        self.base_url = validate_base_url(
            base_url or os.environ.get("NODECODE_BASE_URL") or DEFAULT_API_URL,
            label="NODECODE_BASE_URL",
        )
        self.site_url = validate_base_url(
            site_url or os.environ.get("NODECODE_SITE_URL") or DEFAULT_SITE_URL,
            label="NODECODE_SITE_URL",
        )
        if timeout <= 0:
            raise ConfigError("timeout must be positive")
        if max_retries < 0:
            raise ConfigError("max_retries must be non-negative")
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self.retry_backoff = float(retry_backoff)
        self._sleep = sleep_fn
        self._ssl_context = build_ssl_context()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=self._ssl_context),
            _NoRedirectHandler(),
        )

    def _require_key(self) -> str:
        if not self.api_key:
            raise AuthError(
                "NODECODE_API_KEY is required for this endpoint. Create one at https://nodecode.ai/account/keys",
                status=401,
                code="missing_api_key",
            )
        return self.api_key

    def _headers(
        self,
        *,
        require_auth: bool,
        anthropic_auth: bool = False,
        accept: str = "application/json",
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        hdrs = {
            "Accept": accept,
            "User-Agent": USER_AGENT,
        }
        if require_auth:
            key = self._require_key()
            if anthropic_auth:
                hdrs["x-api-key"] = key
            else:
                hdrs["Authorization"] = f"Bearer {key}"
        elif self.api_key:
            hdrs["Authorization"] = f"Bearer {self.api_key}"
        if extra:
            hdrs.update(extra)
        return hdrs

    def _raise_http_error(self, err: urllib.error.HTTPError) -> None:
        raw = b""
        try:
            raw = err.read() or b""
        except Exception:
            pass
        msg, code, refill_url, body = _extract_error_payload(raw)
        if err.code in (301, 302, 303, 307, 308):
            raise ApiError(
                f"HTTP {err.code}: {err.reason}",
                status=err.code,
                code="redirect_refused",
                body=body,
            )
        if err.code in (401, 403):
            raise AuthError(f"HTTP {err.code}: {msg}", status=err.code, code=code, body=body)
        if err.code == 402:
            suffix = f" (refill: {refill_url})" if refill_url else ""
            raise PaymentRequiredError(f"HTTP 402: {msg}{suffix}", refill_url=refill_url, body=body)
        if err.code == 429:
            retry_after = _parse_retry_after(err.headers.get("Retry-After") if err.headers else None)
            raise RateLimitError(f"HTTP 429: {msg}", retry_after=retry_after, body=body)
        raise ApiError(f"HTTP {err.code}: {msg}", status=err.code, code=code, body=body)

    def _open_with_retries(
        self,
        method: str,
        url: str,
        *,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str],
    ):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req_headers = dict(headers)
        if data is not None:
            req_headers["Content-Type"] = "application/json"

        attempt = 0
        while True:
            req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
            try:
                return self._opener.open(req, timeout=self.timeout)
            except urllib.error.HTTPError as err:
                if err.code in _RETRYABLE_STATUSES and attempt < self.max_retries:
                    retry_after = _parse_retry_after(err.headers.get("Retry-After") if err.headers else None)
                    delay = retry_after if retry_after is not None else self.retry_backoff * (2 ** attempt)
                    try:
                        err.close()
                    except Exception:
                        pass
                    self._sleep(min(delay, 30.0))
                    attempt += 1
                    continue
                self._raise_http_error(err)
            except urllib.error.URLError as err:
                if attempt < self.max_retries:
                    delay = self.retry_backoff * (2 ** attempt)
                    self._sleep(min(delay, 30.0))
                    attempt += 1
                    continue
                raise ApiError(f"Network error contacting {url}: {redact_secrets(str(err.reason))}") from err

    def request_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        require_auth: bool = True,
        anthropic_auth: bool = False,
        use_site_url: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        base = self.site_url if use_site_url else self.base_url
        url = f"{base}{path}"
        hdrs = self._headers(
            require_auth=require_auth,
            anthropic_auth=anthropic_auth,
            extra=extra_headers,
        )
        with self._open_with_retries(method, url, payload=payload, headers=hdrs) as resp:
            raw = resp.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ApiError(f"Invalid JSON response from {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            return {"data": parsed}
        return parsed

    # ---- Public endpoints ----

    def list_models(self) -> dict[str, Any]:
        return self.request_json("GET", "/v1/models", require_auth=False)

    def get_model(self, model_id: str) -> dict[str, Any]:
        quoted = urllib.parse.quote(model_id, safe="")
        return self.request_json("GET", f"/v1/models/{quoted}", require_auth=False)

    def list_crypto_coins(self) -> dict[str, Any]:
        return self.request_json("GET", "/api/v1/agent/coins", require_auth=False, use_site_url=True)

    # ---- Authenticated account & usage endpoints ----

    def usage(self) -> dict[str, Any]:
        return self.request_json("GET", "/v1/usage", require_auth=True)

    def agent_balance(self) -> dict[str, Any]:
        return self.request_json("GET", "/api/v1/agent/balance", require_auth=True, use_site_url=True)

    # ---- Inference endpoints ----

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = DEFAULT_MODEL,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra:
            payload.update(extra)
        return self.request_json("POST", "/v1/chat/completions", payload=payload, require_auth=True)

    def chat_completion_stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = DEFAULT_MODEL,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra:
            payload.update(extra)

        url = f"{self.base_url}/v1/chat/completions"
        hdrs = self._headers(require_auth=True, accept="text/event-stream")
        with self._open_with_retries("POST", url, payload=payload, headers=hdrs) as resp:
            data_lines: list[str] = []
            while True:
                raw_line = resp.readline()
                if not raw_line:
                    if data_lines:
                        joined = "\n".join(data_lines).strip()
                        data_lines.clear()
                        if joined and joined != "[DONE]":
                            yield json.loads(joined)
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if not data_lines:
                        continue
                    joined = "\n".join(data_lines).strip()
                    data_lines.clear()
                    if joined == "[DONE]":
                        break
                    if joined:
                        yield json.loads(joined)
                elif line.startswith(":"):
                    continue
                elif line.startswith("data:"):
                    val = line[5:]
                    if val.startswith(" "):
                        val = val[1:]
                    data_lines.append(val)

    def decide(
        self,
        prompt: str,
        *,
        system: str | None = None,
        choices: list[str] | None = None,
        max_tokens: int | None = 64,
        model: str = DEFAULT_DECIDE_MODEL,
    ) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        sys_parts: list[str] = []
        if system:
            sys_parts.append(system)
        if choices:
            allowed = ", ".join(choices)
            sys_parts.append(f"Answer with exactly one label from: {allowed}.")
        if sys_parts:
            messages.append({"role": "system", "content": " ".join(sys_parts)})
        messages.append({"role": "user", "content": prompt})
        return self.chat_completion(
            messages,
            model=model,
            temperature=0.0,
            max_tokens=max_tokens,
        )

    def responses(
        self,
        input_value: Any,
        *,
        model: str = DEFAULT_MODEL,
        instructions: str | None = None,
        max_output_tokens: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "input": input_value}
        if instructions:
            payload["instructions"] = instructions
        if max_output_tokens is not None:
            payload["max_output_tokens"] = max_output_tokens
        if extra:
            payload.update(extra)
        return self.request_json("POST", "/v1/responses", payload=payload, require_auth=True)

    def anthropic_messages(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str = DEFAULT_MODEL,
        max_tokens: int = 1024,
        system: str | None = None,
        anthropic_version: str = "2023-06-01",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if system:
            payload["system"] = system
        return self.request_json(
            "POST",
            "/v1/messages",
            payload=payload,
            require_auth=True,
            anthropic_auth=True,
            extra_headers={"anthropic-version": anthropic_version},
        )

    def generate_image(
        self,
        prompt: str,
        *,
        model: str = DEFAULT_IMAGE_MODEL,
        size: str | None = None,
        n: int = 1,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "n": n,
            "response_format": "b64_json",
        }
        if size:
            payload["size"] = size
        return self.request_json("POST", "/v1/images/generations", payload=payload, require_auth=True)
