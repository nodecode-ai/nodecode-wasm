# foresightlabs/nodecode

Zero-install WebAssembly (WASIX) CLI for the [Nodecode](https://nodecode.ai/) inference API and Streamable HTTP MCP server, built by Foresight Labs.

Run [Cyber v1](https://nodecode.ai/cyber) (`1M` context abliterated security model), Decide v1, Image v1, and Nodecode MCP tools inside a portable Wasmer sandbox on Linux, macOS, or Windows - with zero host dependencies and explicit capability flags (`--net`, `--env`, `--volume`).

For the full native coding agent and live Lisp runtime, see the [Nodecode CLI install guide](https://nodecode.ai/docs/install).

## Quick start

Inspect live models and pricing (no API key required):

```bash
wasmer run foresightlabs/nodecode --net -- models
```

List Nodecode's Streamable HTTP MCP tools (no API key required):

```bash
wasmer run foresightlabs/nodecode --net -- mcp tools
```

Stream a chat completion with Cyber v1:

```bash
wasmer run foresightlabs/nodecode --net --env NODECODE_API_KEY="$NODECODE_API_KEY" --   chat "Audit this Nginx config for SSRF and header smuggling risks"
```

Pipe a file into Cyber v1 without giving the sandbox host filesystem access:

```bash
cat nginx.conf | wasmer run foresightlabs/nodecode --net --env NODECODE_API_KEY="$NODECODE_API_KEY" --   chat --system "Return concise security findings." -
```

Or explicitly mount a single read-only directory when reading files or saving generated images:

```bash
wasmer run foresightlabs/nodecode --net   --volume ./out:/out   --env NODECODE_API_KEY="$NODECODE_API_KEY" --   image --out /out/diagram.png "Minimal isometric architecture diagram on white background"
```

## Commands

| Command | Endpoint | Auth | Description |
| --- | --- | --- | --- |
| `models` | `GET /v1/models` | Public | List available Nodecode models, context limits, and live pricing |
| `model <id>` | `GET /v1/models/{id}` | Public | Inspect one model (`nodecode-cyber-v1`, `nodecode-decide-v1`, `nodecode-image-v1`) |
| `coins` | `GET /api/v1/agent/coins` | Public | List supported crypto payment rails for agent top-ups |
| `usage` | `GET /v1/usage` | API key | Inspect remaining plan allowance, prepaid credits, and active concurrency |
| `balance` | `GET /api/v1/agent/balance` | API key | Check prepaid agent credit balance |
| `chat [prompt]` | `POST /v1/chat/completions` | API key | Stream (`--no-stream` to buffer) completions on `nodecode-cyber-v1` (`1M` context) |
| `decide [prompt]` | `POST /v1/chat/completions` | API key | Fast structured classification on `nodecode-decide-v1` (`--choices a,b,c`) |
| `responses [prompt]` | `POST /v1/responses` | API key | Call the OpenAI Responses API |
| `messages [prompt]` | `POST /v1/messages` | API key | Call the Anthropic Messages API (`x-api-key`) |
| `image [prompt]` | `POST /v1/images/generations` | API key | Generate images with `nodecode-image-v1` (`--out /out/file.png`) |
| `mcp tools\|call\|resources\|read\|ping` | `POST https://nodecode.ai/mcp` | Optional | Stateful Streamable HTTP JSON-RPC 2.0 MCP client (JSON and SSE) |

## Security and privacy invariants

- **Sandbox isolation:** Runs inside Wasmer's WebAssembly sandbox with zero host filesystem access unless explicitly mapped via `--volume`.
- **HTTPS enforcement:** Refuses plain `http://` base URLs for any non-loopback host.
- **No credential leakage on redirect:** Refuses HTTP `3xx` redirects so `Authorization` and `x-api-key` headers are never forwarded across origins.
- **Zero prompt logging:** Prompts and responses stream in memory only and are never written to disk; `sk-nc-...` keys are redacted from error output.
- **Zero Data Retention:** Foresight Labs is based in the EU under GDPR with architectural [Zero Data Retention](https://nodecode.ai/zero-data-retention) and zero prompt logging on Nodecode API inference.

## Environment variables

- `NODECODE_API_KEY` - API key from [nodecode.ai/account/keys](https://nodecode.ai/account/keys) (pass via `--env NODECODE_API_KEY=...`)
- `NODECODE_BASE_URL` - Inference API base URL (default: `https://api.nodecode.ai`)
- `NODECODE_SITE_URL` - Site API base URL for agent balance and coins (default: `https://nodecode.ai`)
- `NODECODE_MCP_URL` - Streamable HTTP MCP endpoint (default: `https://nodecode.ai/mcp`)

## Documentation and links

- [Install Nodecode CLI](https://nodecode.ai/docs/install)
- [Cyber v1 documentation](https://nodecode.ai/docs/cyber)
- [Models and context limits](https://nodecode.ai/docs/models)
- [Pricing](https://nodecode.ai/docs/pricing)
- [Zero Data Retention](https://nodecode.ai/zero-data-retention)
- [Source repository on GitHub](https://github.com/nodecode-ai/nodecode-wasm)

## License

MIT License - Copyright (c) 2026 Foresight Labs.
