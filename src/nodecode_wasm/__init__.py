"""Zero-dependency WebAssembly (WASIX) CLI and client for the Nodecode API and MCP server."""

from .client import (
    DEFAULT_API_URL,
    DEFAULT_MODEL,
    DEFAULT_SITE_URL,
    NodecodeClient,
    decode_image_bytes,
    extract_message_text,
    extract_reasoning_text,
)
from .errors import (
    ApiError,
    AuthError,
    ConfigError,
    McpError,
    NodecodeError,
    PaymentRequiredError,
    RateLimitError,
    redact_secrets,
)
from .mcp import DEFAULT_MCP_URL, McpClient

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "DEFAULT_API_URL",
    "DEFAULT_SITE_URL",
    "DEFAULT_MODEL",
    "DEFAULT_MCP_URL",
    "NodecodeClient",
    "McpClient",
    "decode_image_bytes",
    "extract_message_text",
    "extract_reasoning_text",
    "NodecodeError",
    "ConfigError",
    "AuthError",
    "PaymentRequiredError",
    "RateLimitError",
    "ApiError",
    "McpError",
    "redact_secrets",
]
