"""Typed exception hierarchy and secret redaction for Nodecode WASIX CLI."""

from __future__ import annotations

import re
from typing import Any

_KEY_PATTERN = re.compile(r"sk-nc-[A-Za-z0-9_-]+")
_BEARER_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


def redact_secrets(text: str) -> str:
    """Scrub Nodecode API keys and bearer tokens from diagnostic strings."""
    if not text:
        return text
    cleaned = _KEY_PATTERN.sub("sk-nc-[REDACTED]", text)
    cleaned = _BEARER_PATTERN.sub(r"\1[REDACTED]", cleaned)
    return cleaned


class NodecodeError(Exception):
    """Base error for Nodecode client and CLI operations."""

    exit_code: int = 5

    def __init__(self, message: str) -> None:
        super().__init__(redact_secrets(message))


class ConfigError(NodecodeError):
    """Invalid configuration, URL scheme, or CLI arguments."""

    exit_code: int = 2


class ApiError(NodecodeError):
    """HTTP or transport error returned by the Nodecode API."""

    exit_code: int = 5

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.body = body


class AuthError(ApiError):
    """Authentication failure (HTTP 401 or 403)."""

    exit_code: int = 3


class PaymentRequiredError(ApiError):
    """Insufficient balance or quota (HTTP 402)."""

    exit_code: int = 4

    def __init__(
        self,
        message: str,
        *,
        refill_url: str | None = None,
        body: Any = None,
    ) -> None:
        super().__init__(message, status=402, code="payment_required", body=body)
        self.refill_url = refill_url


class RateLimitError(ApiError):
    """Rate limit exceeded (HTTP 429)."""

    exit_code: int = 5

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        body: Any = None,
    ) -> None:
        super().__init__(message, status=429, code="rate_limit_exceeded", body=body)
        self.retry_after = retry_after


class McpError(NodecodeError):
    """Protocol or JSON-RPC error returned by the Nodecode MCP endpoint."""

    exit_code: int = 5

    def __init__(self, message: str, *, rpc_code: int | None = None, data: Any = None) -> None:
        super().__init__(message)
        self.rpc_code = rpc_code
        self.data = data
