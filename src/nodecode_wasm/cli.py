"""Command-line interface for the Nodecode WebAssembly (WASIX) package."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .client import (
    DEFAULT_DECIDE_MODEL,
    DEFAULT_IMAGE_MODEL,
    DEFAULT_MODEL,
    NodecodeClient,
    decode_image_bytes,
    extract_message_text,
    extract_reasoning_text,
)
from .errors import ConfigError, NodecodeError
from .mcp import McpClient


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _read_prompt(parts: list[str], *, file_path: str | None = None) -> str:
    chunks: list[str] = []
    if parts == ["-"]:
        chunks.append(sys.stdin.read())
    elif parts:
        chunks.append(" ".join(parts))
    elif not sys.stdin.isatty():
        piped = sys.stdin.read()
        if piped.strip():
            chunks.append(piped)
    if file_path:
        try:
            chunks.append(Path(file_path).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ConfigError(f"Could not read --file {file_path!r}: {exc}") from exc
    combined = "\n\n".join(c for c in chunks if c)
    if not combined.strip():
        raise ConfigError("No prompt provided. Pass text as arguments, pipe stdin, or use --file.")
    return combined


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nodecode",
        description="Zero-install WebAssembly (WASIX) CLI for Nodecode inference APIs (Cyber v1, Decide v1, Image v1) and MCP.",
    )
    parser.add_argument("--version", action="version", version=f"nodecode-wasm {__version__}")
    parser.add_argument("--base-url", help="Override API base URL (default: NODECODE_BASE_URL or https://api.nodecode.ai)")
    parser.add_argument("--site-url", help="Override site base URL (default: NODECODE_SITE_URL or https://nodecode.ai)")
    parser.add_argument("--mcp-url", help="Override MCP endpoint URL (default: NODECODE_MCP_URL or https://nodecode.ai/mcp)")
    parser.add_argument("--timeout", type=float, default=120.0, help="HTTP timeout in seconds (default: 120)")
    parser.add_argument("--retries", type=int, default=2, help="Retries on 429/5xx errors (default: 2)")

    sub = parser.add_subparsers(dest="command")

    p_models = sub.add_parser("models", help="List live Nodecode models and pricing (no API key required)")
    p_models.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_model = sub.add_parser("model", help="Inspect a single model by ID (no API key required)")
    p_model.add_argument("model_id", help="Model ID (e.g. nodecode-cyber-v1)")
    p_model.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_coins = sub.add_parser("coins", help="List supported crypto payment rails for agent funding (no API key required)")
    p_coins.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_usage = sub.add_parser("usage", help="Show remaining plan allowance and prepaid credits")
    p_usage.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_bal = sub.add_parser("balance", help="Show prepaid agent credit balance")
    p_bal.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_chat = sub.add_parser("chat", help="Send a chat completion to Cyber v1 or another Nodecode model")
    p_chat.add_argument("prompt", nargs="*", help="Prompt text, or '-' to read stdin")
    p_chat.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"Model ID (default: {DEFAULT_MODEL})")
    p_chat.add_argument("-s", "--system", help="Optional system prompt")
    p_chat.add_argument("-f", "--file", dest="file_path", help="Append UTF-8 file contents to prompt (mount dir with --volume)")
    p_chat.add_argument("--messages-file", help="JSON file containing full OpenAI-format messages array")
    p_chat.add_argument("--temperature", type=float, help="Sampling temperature")
    p_chat.add_argument("--max-tokens", type=int, help="Maximum completion tokens")
    p_chat.add_argument("--no-stream", action="store_true", help="Disable SSE streaming and wait for full JSON response")
    p_chat.add_argument("--show-reasoning", action="store_true", help="Write reasoning deltas to stderr")
    p_chat.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON response (implies --no-stream)")

    p_decide = sub.add_parser("decide", help="Run a fast classification prompt on Decide v1")
    p_decide.add_argument("prompt", nargs="*", help="Input text to classify")
    p_decide.add_argument("-m", "--model", default=DEFAULT_DECIDE_MODEL, help=f"Model ID (default: {DEFAULT_DECIDE_MODEL})")
    p_decide.add_argument("-s", "--system", help="Optional rubric or classification instruction")
    p_decide.add_argument("--choices", help="Comma-separated allowed labels (e.g. allow,block,review)")
    p_decide.add_argument("--max-tokens", type=int, default=64, help="Maximum tokens (default: 64)")
    p_decide.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_resp = sub.add_parser("responses", help="Call the OpenAI Responses API (/v1/responses)")
    p_resp.add_argument("prompt", nargs="*", help="Input text")
    p_resp.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"Model ID (default: {DEFAULT_MODEL})")
    p_resp.add_argument("--instructions", help="Optional system instructions")
    p_resp.add_argument("--max-output-tokens", type=int, help="Maximum output tokens")
    p_resp.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_msg = sub.add_parser("messages", help="Call the Anthropic Messages API (/v1/messages)")
    p_msg.add_argument("prompt", nargs="*", help="User prompt")
    p_msg.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"Model ID (default: {DEFAULT_MODEL})")
    p_msg.add_argument("-s", "--system", help="Optional system prompt")
    p_msg.add_argument("--max-tokens", type=int, default=1024, help="Maximum output tokens (default: 1024)")
    p_msg.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_img = sub.add_parser("image", help="Generate an image with Image v1 (/v1/images/generations)")
    p_img.add_argument("prompt", nargs="*", help="Image prompt")
    p_img.add_argument("-m", "--model", default=DEFAULT_IMAGE_MODEL, help=f"Model ID (default: {DEFAULT_IMAGE_MODEL})")
    p_img.add_argument("--size", help="Optional image size (e.g. 1024x1024)")
    p_img.add_argument("--out", help="Write decoded image bytes to file path (mount dir with --volume)")
    p_img.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_mcp = sub.add_parser("mcp", help="Interact with Nodecode's Streamable HTTP MCP endpoint")
    mcp_sub = p_mcp.add_subparsers(dest="mcp_command")

    p_mt = mcp_sub.add_parser("tools", help="List available MCP tools")
    p_mt.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_mc = mcp_sub.add_parser("call", help="Invoke an MCP tool by name")
    p_mc.add_argument("tool_name", help="Tool name")
    p_mc.add_argument("--args", default="{}", help="JSON object of tool arguments (default: {})")
    p_mc.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_mr = mcp_sub.add_parser("resources", help="List MCP resources")
    p_mr.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_mrd = mcp_sub.add_parser("read", help="Read an MCP resource URI")
    p_mrd.add_argument("uri", help="Resource URI")
    p_mrd.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    p_mp = mcp_sub.add_parser("ping", help="Initialize and ping the MCP server")
    p_mp.add_argument("--json", dest="as_json", action="store_true", help="Print raw JSON")

    return parser


def _cmd_models(client: NodecodeClient, as_json: bool) -> int:
    data = client.list_models()
    if as_json:
        _print_json(data)
        return 0
    for item in data.get("data") or []:
        mid = item.get("id", "")
        kind = item.get("kind", "")
        ctx = item.get("context_length")
        ctx_str = f"{ctx:,}" if isinstance(ctx, int) else "-"
        pricing = item.get("pricing") or {}
        if "per_image" in pricing:
            price_str = f"${pricing['per_image']}/image"
        elif "input_per_million" in pricing:
            price_str = f"${pricing['input_per_million']}/M in, ${pricing.get('output_per_million', 0)}/M out"
        else:
            price_str = "-"
        print(f"{mid:22s}  {kind:6s}  ctx={ctx_str:10s}  {price_str}")
    return 0


def _cmd_chat(client: NodecodeClient, args: argparse.Namespace) -> int:
    if args.messages_file:
        try:
            messages = json.loads(Path(args.messages_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"Could not load --messages-file: {exc}") from exc
        if not isinstance(messages, list):
            raise ConfigError("--messages-file must contain a JSON array of messages")
    else:
        prompt = _read_prompt(args.prompt, file_path=args.file_path)
        messages = []
        if args.system:
            messages.append({"role": "system", "content": args.system})
        messages.append({"role": "user", "content": prompt})

    if args.as_json or args.no_stream:
        res = client.chat_completion(
            messages,
            model=args.model,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
        )
        if args.as_json:
            _print_json(res)
        else:
            if args.show_reasoning:
                reasoning = extract_reasoning_text(res)
                if reasoning:
                    print(reasoning, file=sys.stderr)
            print(extract_message_text(res))
        return 0

    wrote_any = False
    for chunk in client.chat_completion_stream(
        messages,
        model=args.model,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
    ):
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = (choices[0] or {}).get("delta") or {}
        if args.show_reasoning:
            r_delta = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(r_delta, str) and r_delta:
                sys.stderr.write(r_delta)
                sys.stderr.flush()
        c_delta = delta.get("content")
        if isinstance(c_delta, str) and c_delta:
            sys.stdout.write(c_delta)
            sys.stdout.flush()
            wrote_any = True
    if wrote_any:
        sys.stdout.write("\n")
        sys.stdout.flush()
    return 0


def _cmd_mcp(mcp: McpClient, args: argparse.Namespace) -> int:
    sub = args.mcp_command
    if not sub:
        raise ConfigError("Specify an mcp subcommand: tools, call, resources, read, or ping")
    if sub == "ping":
        init = mcp.initialize()
        pong = mcp.ping()
        out = {
            "server": init.get("serverInfo"),
            "protocolVersion": init.get("protocolVersion"),
            "sessionId": mcp.session_id,
            "ping": pong,
        }
        if args.as_json:
            _print_json(out)
        else:
            info = init.get("serverInfo") or {}
            print(f"ok server={info.get('name', 'unknown')} version={info.get('version', 'unknown')}")
        return 0
    if sub == "tools":
        res = mcp.list_tools()
        if args.as_json:
            _print_json(res)
        else:
            for t in res.get("tools") or []:
                desc = (t.get("description") or "").splitlines()[0][:80]
                print(f"{t.get('name', ''):28s}  {desc}")
        return 0
    if sub == "call":
        try:
            tool_args = json.loads(args.args)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Invalid JSON in --args: {exc}") from exc
        if not isinstance(tool_args, dict):
            raise ConfigError("--args must decode to a JSON object")
        res = mcp.call_tool(args.tool_name, tool_args)
        if args.as_json:
            _print_json(res)
        else:
            blocks = res.get("content") or []
            printed = False
            for b in blocks:
                if isinstance(b, dict) and isinstance(b.get("text"), str):
                    print(b["text"])
                    printed = True
            if not printed:
                _print_json(res)
        return 0
    if sub == "resources":
        res = mcp.list_resources()
        if args.as_json:
            _print_json(res)
        else:
            for r in res.get("resources") or []:
                print(f"{r.get('uri', '')}  {r.get('name', '')}")
        return 0
    if sub == "read":
        res = mcp.read_resource(args.uri)
        if args.as_json:
            _print_json(res)
        else:
            contents = res.get("contents") or []
            if contents and isinstance(contents[0], dict) and isinstance(contents[0].get("text"), str):
                print(contents[0]["text"])
            else:
                _print_json(res)
        return 0
    raise ConfigError(f"Unknown mcp subcommand: {sub}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    try:
        if args.command == "mcp":
            mcp = McpClient(endpoint=args.mcp_url, timeout=args.timeout)
            return _cmd_mcp(mcp, args)

        client = NodecodeClient(
            base_url=args.base_url,
            site_url=args.site_url,
            timeout=args.timeout,
            max_retries=args.retries,
        )

        if args.command == "models":
            return _cmd_models(client, args.as_json)
        if args.command == "model":
            data = client.get_model(args.model_id)
            _print_json(data)
            return 0
        if args.command == "coins":
            data = client.list_crypto_coins()
            if args.as_json:
                _print_json(data)
            else:
                coins = data.get("coins") or data.get("data") or []
                if isinstance(coins, list) and coins:
                    for c in coins:
                        if isinstance(c, dict):
                            code = c.get("coin") or c.get("code") or c.get("symbol") or c.get("id") or ""
                            net = c.get("network") or c.get("chain") or ""
                            std = c.get("standard") or c.get("token_standard") or ""
                            label = c.get("label") or c.get("name") or ""
                            min_usd = c.get("min_usd")
                            min_s = f"min=${min_usd}" if min_usd is not None else ""
                            parts = [p for p in (f"{code:12s}", f"{net:14s}", f"{std:10s}", label, min_s) if p.strip()]
                            print("  ".join(parts))
                        else:
                            print(c)
                else:
                    _print_json(data)
            return 0
        if args.command == "usage":
            _print_json(client.usage())
            return 0
        if args.command == "balance":
            _print_json(client.agent_balance())
            return 0
        if args.command == "chat":
            return _cmd_chat(client, args)
        if args.command == "decide":
            prompt = _read_prompt(args.prompt)
            choices = [c.strip() for c in args.choices.split(",") if c.strip()] if args.choices else None
            res = client.decide(
                prompt,
                system=args.system,
                choices=choices,
                max_tokens=args.max_tokens,
                model=args.model,
            )
            if args.as_json:
                _print_json(res)
            else:
                print(extract_message_text(res))
            return 0
        if args.command == "responses":
            prompt = _read_prompt(args.prompt)
            res = client.responses(
                prompt,
                model=args.model,
                instructions=args.instructions,
                max_output_tokens=args.max_output_tokens,
            )
            if args.as_json:
                _print_json(res)
            else:
                print(extract_message_text(res))
            return 0
        if args.command == "messages":
            prompt = _read_prompt(args.prompt)
            res = client.anthropic_messages(
                [{"role": "user", "content": prompt}],
                model=args.model,
                max_tokens=args.max_tokens,
                system=args.system,
            )
            if args.as_json:
                _print_json(res)
            else:
                print(extract_message_text(res))
            return 0
        if args.command == "image":
            prompt = _read_prompt(args.prompt)
            res = client.generate_image(prompt, model=args.model, size=args.size)
            if args.out:
                raw = decode_image_bytes(res)
                Path(args.out).write_bytes(raw)
                print(f"Saved {len(raw)} bytes to {args.out}")
            else:
                _print_json(res)
            return 0
        parser.print_help()
        return 2
    except NodecodeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
