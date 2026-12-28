# MrBunnyAI Official MCP Server (`MrBunnyAI-MCP`)

The official [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server for **[MrBunnyAI](https://mrbunnyai-koushiktummepalli.vercel.app/)**, built directly as an extension of the existing [MrBunny-AI_V3](https://github.com/Koushik-Tummepalli/MrBunny-AI_V3) backend.

This server does **not** mock or fake responses. Every tool proxies to the real MrBunnyAI Vercel API routes (`/api/chat`, `/api/ocr`, `/api/image`, `/api/music`) or the exact same English Wikipedia MediaWiki API used by `api/chat.js`, while enforcing strict input validation, authentication, rate limiting, timeouts, and secret redaction.

---

## Architecture

```
MCP Client (Claude, Cursor, Antigravity, MCP Inspector, etc.)
   │
   │  HTTPS / Streamable HTTP (POST / GET / DELETE /mcp)
   │  Authorization: Bearer <MCP_API_KEY or FIREBASE_ID_TOKEN>
   │  X-MrBunny-Firebase-Token: <FIREBASE_ID_TOKEN> (optional when using MCP_API_KEY)
   ▼
MrBunnyAI-MCP (Python + official mcp>=2.0 SDK + Starlette + Uvicorn)
   ├── SecurityAndAuthMiddleware  (Bearer auth, sliding-window rate limit, CORS, security headers)
   ├── tools.py                   (Pydantic-validated MCP tool definitions)
   ├── client.py                  (Async httpx client for MrBunny-AI_V3 + Wikipedia)
   ├── auth.py                    (Constant-time API key + Firebase Identity Toolkit verification)
   ├── config.py                  (Environment-variable settings; no hardcoded secrets)
   ├── errors.py                  (Secret-safe structured error types)
   └── logging_config.py          (Automatic credential/JWT redaction in logs)
   │
   ├──► https://mrbunnyai-koushiktummepalli.vercel.app/api/chat    (OpenRouter chat + vision + Wikipedia)
   ├──► https://mrbunnyai-koushiktummepalli.vercel.app/api/ocr     (OCR.space — when OCR_API_KEY is set)
   ├──► https://mrbunnyai-koushiktummepalli.vercel.app/api/image   (OpenRouter Recraft V4.1 Flash V2 free)
   ├──► https://mrbunnyai-koushiktummepalli.vercel.app/api/music   (Treblo v3 async create + status polling)
   └──► https://en.wikipedia.org/w/api.php                         (Public Wikipedia search — no key needed)
```

### Project layout

```text
MrBunnyAI-MCP/
├── src/mrbunny_mcp/
│   ├── __init__.py
│   ├── __main__.py        # Entry point (--transport streamable-http | stdio)
│   ├── auth.py            # API key & Firebase ID token auth + per-request context
│   ├── client.py          # Real MrBunny-AI_V3 HTTP client + Wikipedia search
│   ├── config.py          # Validated env config
│   ├── errors.py          # Safe public errors
│   ├── logging_config.py  # Secret-redacting log filter
│   ├── rate_limit.py      # Sliding-window rate limiter
│   ├── server.py          # MCPServer + ASGI Streamable HTTP app + /health
│   └── tools.py           # MCP tool registrations
├── tests/
│   ├── test_auth.py
│   ├── test_client.py
│   ├── test_config_and_validation.py
│   ├── test_mcp_protocol.py
│   └── test_live_integration.py
├── .env.example
├── .gitignore
├── Dockerfile
├── render.yaml
├── pyproject.toml
├── requirements.txt
└── README.md
```

---

## Available MCP Tools

| Tool | Backend | Auth Required | Status | Notes |
| --- | --- | --- | --- | --- |
| `get_mrbunny_capabilities` | Local config | Endpoint auth only | **Working** | Reports enabled tools, providers, and requirements accurately |
| `search_wikipedia` | `en.wikipedia.org/w/api.php` | No Firebase token | **Working** | Exact MediaWiki query used by `MrBunny-AI_V3/api/chat.js` (no API key needed) |
| `ask_mrbunny` | `POST /api/chat` | **Firebase ID token** | **Implemented (live auth verified)** | Reuses MrBunnyAI system prompt, OpenRouter routing, Wikipedia grounding, and Backpack memory |
| `extract_text_from_image` | `POST /api/ocr` | **Firebase ID token** | **Enabled in `render.yaml` (live test pending)** | `OCR_API_KEY` is configured as a production secret on `mrbunnyai-koushiktummepalli` (Vercel). Live OCR test requires a Firebase ID token |
| `generate_image` | `POST /api/image` | **Firebase ID token** | **Implemented** | Uses OpenRouter `recraft/recraft-v4.1-flash-v2:free`; returns base64 data URL |
| `generate_music` | `POST /api/music` | **Firebase ID token** | **Implemented** | Async Treblo v3 (`action="create"` returns `task_id`, poll with `action="status"`) |
| `generate_video` | *None on Vercel backend* | N/A | **Not exposed** | In `MrBunny-AI_V3`, video runs browser-side via `Lightricks/LTX-2-3` on Hugging Face ZeroGPU using each user's own HF OAuth token. Reported honestly by `get_mrbunny_capabilities` |

> **Recommended phased rollout:** Start clients with `get_mrbunny_capabilities`, `search_wikipedia`, and `ask_mrbunny`, configure `OCR_API_KEY` on MrBunnyAI Vercel to enable `extract_text_from_image`, then rely on `generate_image` and `generate_music`.

---

## Security Notes

- **Zero hardcoded secrets:** All credentials are read from environment variables.
- **No secret leakage:** Logs automatically redact Bearer tokens, JWTs, OpenRouter/Treblo/Google API keys, and query-string secrets. Error messages returned to MCP clients never include stack traces or credentials.
- **Strict input validation:** Every tool validates lengths, types, roles, image magic bytes (PNG/JPEG/WEBP/GIF, max 5 MB decoded), and URL schemes (`https://` only for returned media/Wikipedia URLs).
- **Authentication:**
  - `MCP_AUTH_REQUIRED=true` by default.
  - Supports **static `MCP_API_KEY`** (constant-time `hmac.compare_digest` check) **and/or Firebase ID token verification** via Google Identity Toolkit (`FIREBASE_API_KEY`).
  - If `MCP_AUTH_REQUIRED=true` and neither `MCP_API_KEY` nor `FIREBASE_API_KEY` is configured, the server fails closed with `503`.
- **DNS rebinding & CORS protection:** Built-in `TransportSecuritySettings` host allowlist (`MCP_ALLOWED_HOSTS`) plus explicit `ALLOWED_ORIGINS` allowlist.
- **Rate limiting & timeouts:** Per-client sliding-window rate limiter (`429` with `Retry-After`), bounded request body size (8 MB), and explicit timeouts on all upstream HTTP calls.
- **Important note on `MrBunny-AI_V3`:** During repository inspection, `MrBunny-AI_V3/lib/secrets.js` contained provider credentials checked into the repo and a placeholder `OCR_API_KEY`. **No values from that file were copied into `MrBunnyAI-MCP`.** Rotate any exposed keys and move them to Vercel environment variables before making `MrBunny-AI_V3` public.

---

## Installation & Local Development

Requires **Python 3.11+**.

```bash
git clone https://github.com/Koushik-Tummepalli/MrBunnyAI-MCP.git
cd MrBunnyAI-MCP

python -m venv .venv
# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

pip install -e ".[dev]"
cp .env.example .env
```

Edit `.env` with your local settings. Generate an API key with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### Run locally (Streamable HTTP)

```bash
python -m mrbunny_mcp --transport streamable-http
```

- Health check: `GET http://127.0.0.1:8000/health`
- MCP endpoint: `http://127.0.0.1:8000/mcp`

### Run locally (stdio — for desktop MCP clients or MCP Inspector)

```bash
python -m mrbunny_mcp --transport stdio
```

### Inspect with MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

Select **Streamable HTTP**, enter `http://127.0.0.1:8000/mcp`, and add header:
- `Authorization: Bearer <YOUR_MCP_API_KEY>`
- `X-MrBunny-Firebase-Token: <YOUR_FIREBASE_ID_TOKEN>` *(needed for `ask_mrbunny`, `generate_image`, `generate_music`, and `extract_text_from_image`)*

---

## Environment Variables

See [`.env.example`](./.env.example) for the complete annotated list:

| Variable | Default | Description |
| --- | --- | --- |
| `MRBUNNY_API_BASE_URL` | `https://mrbunnyai-koushiktummepalli.vercel.app` | Base URL of the deployed MrBunnyAI backend (`https://` required for non-local hosts) |
| `HOST` / `PORT` | `0.0.0.0` / `8000` | Server bind address |
| `MCP_PATH` | `/mcp` | Streamable HTTP endpoint path |
| `MCP_STATELESS_HTTP` | `false` | Set `true` for horizontally scaled or serverless deployments |
| `MCP_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated allowed `Host` headers (add your deployed domain!) |
| `ALLOWED_ORIGINS` | *(empty)* | Comma-separated allowed browser origins (leave blank for server-to-server) |
| `MCP_AUTH_REQUIRED` | `true` | Enforce authentication on `/mcp` |
| `MCP_API_KEY` | *(empty)* | Static Bearer API key for MCP endpoint auth |
| `FIREBASE_API_KEY` | *(empty)* | Optional Firebase Web API key to pre-verify Firebase ID tokens |
| `MRBUNNY_FIREBASE_ID_TOKEN` | *(empty)* | Local/personal testing only — **never** set on shared deployments |
| `RATE_LIMIT_REQUESTS` / `RATE_LIMIT_WINDOW_SECONDS` | `60` / `60` | Per-client sliding window limits |
| `MRBUNNY_REQUEST_TIMEOUT_SECONDS` | `45` | Upstream backend timeout |
| `WIKIPEDIA_TIMEOUT_SECONDS` | `10` | Wikipedia API timeout |
| `MEDIA_REQUEST_TIMEOUT_SECONDS` | `90` | Image/OCR timeout |
| `MRBUNNY_OCR_ENABLED` | `false` | Enable `extract_text_from_image` once `OCR_API_KEY` is configured on MrBunnyAI |
| `MRBUNNY_IMAGE_ENABLED` | `true` | Enable `generate_image` |
| `MRBUNNY_MUSIC_ENABLED` | `true` | Enable `generate_music` |
| `MRBUNNY_VIDEO_ENABLED` | `false` | Video backend not present in `MrBunny-AI_V3` |

---

## Testing

```bash
# Unit + end-to-end Streamable HTTP MCP protocol tests (uses real MCP ClientSession)
pytest -m "not live" -v

# Live integration tests (hits real Wikipedia API + verifies MrBunnyAI backend reachability & auth)
pytest -m live -v

# Optional: also run live authenticated /api/chat test
MRBUNNY_TEST_FIREBASE_TOKEN="<your-firebase-id-token>" pytest -m live -v
```

---

## Deployment Evaluation (Why NOT Vercel for Python MCP?)

| Platform | Persistent Streamable HTTP / SSE | Execution Limits | Cost | Recommendation |
| --- | --- | --- | --- | --- |
| **Render** | Yes (Docker ASGI service) | No short serverless timeout; free tier sleeps after inactivity | Free tier / low-cost paid | **Best free start** (`render.yaml` included) |
| **Fly.io** | Yes (Docker) | Persistent VM, low latency | Low-cost | Great always-on option |
| **Railway** | Yes (Docker) | Persistent container, easy env vars | Low-cost usage | Great always-on option |
| **Vercel (Python serverless)** | Limited — stateless lambdas break sticky `Mcp-Session-Id` & long SSE streams | Strict execution time limits | Free tier | Not recommended for stateful Streamable HTTP MCP |

### Deploy to Render (Blueprint)

1. Push this repository to GitHub as `MrBunnyAI-MCP`.
2. In Render, choose **New → Blueprint** and select the repository (`render.yaml` is detected automatically).
3. Configure the prompted secrets:
   - `MCP_ALLOWED_HOSTS` → `<your-service>.onrender.com`
   - `MCP_API_KEY` → strong random token
   - `FIREBASE_API_KEY` → *(optional)* MrBunnyAI Firebase Web API key
4. Your public HTTPS MCP endpoint will be:
   `https://<your-service>.onrender.com/mcp`
   Health check: `https://<your-service>.onrender.com/health`

*(Free Render instances spin down after idle periods, causing a short cold start on the first request.)*

---

## Connecting MCP Clients

Generic Streamable HTTP configuration:

```json
{
  "mcpServers": {
    "mrbunnyai": {
      "url": "https://<your-service>.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_MCP_API_KEY>",
        "X-MrBunny-Firebase-Token": "<YOUR_FIREBASE_ID_TOKEN>"
      }
    }
  }
}
```

### Example tool calls

```json
// 1. Check capabilities
{ "name": "get_mrbunny_capabilities", "arguments": {} }

// 2. Search Wikipedia (no Firebase token needed)
{ "name": "search_wikipedia", "arguments": { "query": "Model Context Protocol", "limit": 3 } }

// 3. Ask MrBunnyAI (requires Firebase ID token)
{
  "name": "ask_mrbunny",
  "arguments": {
    "question": "Explain black holes simply for a high school student.",
    "wikipedia_search": true,
    "time_zone": "America/Los_Angeles"
  }
}

// 4. Generate an image (requires Firebase ID token)
{ "name": "generate_image", "arguments": { "prompt": "A friendly cartoon bunny wearing headphones coding on a laptop" } }

// 5. Generate music (step 1: create, step 2: poll status)
{ "name": "generate_music", "arguments": { "action": "create", "prompt": "Upbeat lo-fi study beat with soft piano" } }
{ "name": "generate_music", "arguments": { "action": "status", "task_id": "<task_id_from_step_1>" } }
```

---

## License

MIT
