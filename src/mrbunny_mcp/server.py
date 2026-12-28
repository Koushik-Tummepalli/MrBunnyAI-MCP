"""MCPServer construction and Streamable HTTP ASGI application."""

from __future__ import annotations

import html as html_lib
import json
import logging
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .auth import authenticate_http_headers, reset_current_auth, set_current_auth
from .client import MrBunnyClient
from .config import Settings
from .errors import MrBunnyMCPError
from .rate_limit import SlidingWindowRateLimiter
from .tools import register_tools

logger = logging.getLogger("mrbunny_mcp.server")

DEFAULT_MAX_REQUEST_BODY_SIZE = 8 * 1024 * 1024  # 8 MB (supports <=5 MB base64 OCR images)


def _expand_allowed_hosts(hosts: tuple[str, ...]) -> list[str]:
    expanded: list[str] = []
    for raw in hosts:
        host = raw.strip()
        if not host:
            continue
        expanded.append(host)
        if ":" not in host and not host.endswith("*"):
            expanded.append(f"{host}:*")
    return list(dict.fromkeys(expanded))


def create_mcp_server(
    settings: Settings | None = None,
    *,
    client: MrBunnyClient | None = None,
) -> MCPServer:
    """Create and configure the official MrBunnyAI MCPServer instance."""
    cfg = settings or Settings.from_env()
    mrbunny_client = client or MrBunnyClient(cfg)

    mcp = MCPServer(
        name="MrBunnyAI",
        title="MrBunnyAI Official MCP Server",
        version=__version__,
        description=(
            "Official Model Context Protocol server extending MrBunnyAI "
            "(chat, Wikipedia search, OCR, image generation, and music generation)."
        ),
        instructions=(
            "Use get_mrbunny_capabilities first to check which tools are enabled "
            "and whether they require a MrBunnyAI Firebase ID token. "
            "search_wikipedia works without a Firebase token."
        ),
        website_url=cfg.mrbunny_api_base_url,
        log_level=cfg.log_level,  # type: ignore[arg-type]
    )

    register_tools(mcp, mrbunny_client)

    @mcp.custom_route("/", methods=["GET"])
    async def index(request: Request) -> Response:
        info = {
            "service": "MrBunnyAI Official MCP Server",
            "version": __version__,
            "status": "ok",
            "transport": "streamable-http",
            "mcp_endpoint": cfg.mcp_path,
            "health": "/health",
            "auth_required": cfg.auth_required,
            "website": cfg.mrbunny_api_base_url,
            "repository": "https://github.com/Koushik-Tummepalli/MrBunnyAI-MCP",
            "tools": [
                "get_mrbunny_capabilities",
                "search_wikipedia",
                "ask_mrbunny",
                "extract_text_from_image",
                "generate_image",
                "generate_music",
            ],
            "note": (
                "Connect an MCP client to /mcp using 'Authorization: Bearer <MCP_API_KEY>'. "
                "Protected MrBunnyAI tools also require 'X-MrBunny-Firebase-Token: <Firebase ID token>'."
            ),
        }
        accept = request.headers.get("accept", "")
        if "text/html" in accept:
            html = (
                "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>MrBunnyAI MCP Server</title>"
                "<style>"
                "body{font-family:system-ui,-apple-system,sans-serif;background:#0f1016;color:#f3f4f8;"
                "margin:0;padding:40px 20px;line-height:1.55}"
                ".card{max-width:680px;margin:0 auto;background:#191b26;border:1px solid #2b2f42;"
                "border-radius:16px;padding:28px 32px}"
                "h1{margin:0 0 8px;font-size:1.6rem}p{color:#c4c8d8;margin:8px 0}"
                "code{background:#0f1016;padding:2px 6px;border-radius:6px;color:#9ef0b8}"
                ".badge{display:inline-block;background:#173d26;color:#7ff0a6;padding:3px 10px;"
                "border-radius:999px;font-size:.82rem;margin-bottom:14px}"
                "ul{color:#d8dce8;padding-left:20px}li{margin:4px 0}"
                "a{color:#8ab4ff;text-decoration:none}a:hover{text-decoration:underline}"
                "</style></head><body><div class='card'>"
                "<span class='badge'>Status: Live</span>"
                "<h1>MrBunnyAI Official MCP Server</h1>"
                "<p>Model Context Protocol (Streamable HTTP) server extending "
                f"<a href='{html_lib.escape(cfg.mrbunny_api_base_url, quote=True)}'>MrBunnyAI</a>.</p>"
                f"<p><strong>MCP Endpoint:</strong> <code>{html_lib.escape(cfg.mcp_path)}</code> &nbsp;|&nbsp; "
                "<strong>Health:</strong> <a href='/health'><code>/health</code></a></p>"
                "<p><strong>Authentication:</strong> Send <code>Authorization: Bearer &lt;MCP_API_KEY&gt;</code> "
                "to <code>/mcp</code>. User-scoped tools (<code>ask_mrbunny</code>, "
                "<code>extract_text_from_image</code>, <code>generate_image</code>, "
                "<code>generate_music</code>) also accept "
                "<code>X-MrBunny-Firebase-Token</code>.</p>"
                "<p><strong>Available Tools:</strong></p>"
                "<ul>"
                "<li><code>get_mrbunny_capabilities</code> — Server status &amp; tool availability</li>"
                "<li><code>search_wikipedia</code> — English Wikipedia lookup (no Firebase token required)</li>"
                "<li><code>ask_mrbunny</code> — Chat with MrBunnyAI</li>"
                "<li><code>extract_text_from_image</code> — OCR text reading</li>"
                "<li><code>generate_image</code> — Image generation</li>"
                "<li><code>generate_music</code> — Music generation (create + status)</li>"
                "</ul>"
                "<p style='margin-top:18px;font-size:.9rem'>"
                "<a href='https://github.com/Koushik-Tummepalli/MrBunnyAI-MCP'>GitHub Repository</a>"
                f" &nbsp;&middot;&nbsp; v{__version__}</p>"
                "</div></body></html>"
            )
            return HTMLResponse(html)
        return JSONResponse(info)

    @mcp.custom_route("/health", methods=["GET"])
    async def health_check(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "service": "mrbunnyai-mcp",
                "version": __version__,
                "mcp_path": cfg.mcp_path,
                "auth_required": cfg.auth_required,
                "stateless_http": cfg.stateless_http,
            }
        )

    return mcp


class SecurityAndAuthMiddleware:
    """Pure ASGI middleware enforcing auth, rate limits, CORS, and security headers.

    Pure ASGI avoids buffering SSE / Streamable HTTP responses.
    """

    def __init__(
        self,
        app: ASGIApp,
        settings: Settings,
        rate_limiter: SlidingWindowRateLimiter,
    ) -> None:
        self.app = app
        self.settings = settings
        self.rate_limiter = rate_limiter
        self._allowed_origins = set(settings.allowed_origins)

    async def _send_json(
        self,
        send: Send,
        status_code: int,
        payload: dict[str, Any],
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
            (b"cache-control", b"no-store"),
            (b"referrer-policy", b"no-referrer"),
        ]
        if extra_headers:
            headers.extend(extra_headers)
        await send({"type": "http.response.start", "status": status_code, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    def _cors_headers(self, origin: str) -> list[tuple[bytes, bytes]]:
        if not origin or origin.rstrip("/") not in self._allowed_origins:
            return []
        return [
            (b"access-control-allow-origin", origin.encode("latin-1")),
            (b"vary", b"Origin"),
            (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
            (
                b"access-control-allow-headers",
                b"Content-Type, Authorization, X-MrBunny-Firebase-Token, Mcp-Session-Id, MCP-Protocol-Version",
            ),
            (b"access-control-expose-headers", b"Mcp-Session-Id"),
            (b"access-control-max-age", b"86400"),
        ]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        origin = headers.get("origin", "").strip()
        cors_hdrs = self._cors_headers(origin)

        # Reject disallowed browser origins explicitly.
        if origin and origin.rstrip("/") not in self._allowed_origins and self._allowed_origins:
            await self._send_json(
                send,
                403,
                {"error": "Origin is not allowed.", "code": "origin_forbidden"},
            )
            return

        # CORS preflight.
        if method == "OPTIONS":
            await send(
                {
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        *cors_hdrs,
                        (b"x-content-type-options", b"nosniff"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        # Public landing page and liveness probe (return no secrets or user data).
        if path in {"/", "/health"} and method == "GET":
            await self.app(scope, receive, send)
            return

        # Protect the MCP endpoint.
        client_tuple = scope.get("client")
        client_ip = client_tuple[0] if client_tuple else "unknown"
        try:
            auth_ctx = await authenticate_http_headers(
                headers,
                self.settings,
                client_ip=client_ip,
            )
        except MrBunnyMCPError as exc:
            extra = list(cors_hdrs)
            if exc.status_code == 401:
                extra.append((b"www-authenticate", b"Bearer"))
            await self._send_json(send, exc.status_code, exc.to_public_dict(), extra)
            return

        allowed, retry_after = await self.rate_limiter.allow(auth_ctx.client_key)
        if not allowed:
            await self._send_json(
                send,
                429,
                {
                    "error": f"Rate limit exceeded. Retry in {retry_after} seconds.",
                    "code": "rate_limited",
                },
                [*cors_hdrs, (b"retry-after", str(retry_after).encode("ascii"))],
            )
            return

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                resp_headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in resp_headers}
                defaults = [
                    *cors_hdrs,
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                ]
                for key, val in defaults:
                    if key.lower() not in existing:
                        resp_headers.append((key, val))
                message = {**message, "headers": resp_headers}
            await send(message)

        token = set_current_auth(auth_ctx)
        try:
            await self.app(scope, receive, send_with_security_headers)
        finally:
            reset_current_auth(token)


def create_http_app(
    settings: Settings | None = None,
    *,
    client: MrBunnyClient | None = None,
) -> ASGIApp:
    """Build the production Streamable HTTP ASGI application."""
    cfg = settings or Settings.from_env()
    mcp = create_mcp_server(cfg, client=client)

    allowed_hosts = _expand_allowed_hosts(cfg.allowed_hosts)
    allowed_origins = list(cfg.allowed_origins)
    security_settings = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
        validate_host=True,
        validate_origin=bool(allowed_origins),
    )

    starlette_app = mcp.streamable_http_app(
        streamable_http_path=cfg.mcp_path,
        stateless_http=cfg.stateless_http,
        max_request_body_size=DEFAULT_MAX_REQUEST_BODY_SIZE,
        transport_security=security_settings,
        host=cfg.host,
    )

    limiter = SlidingWindowRateLimiter(
        max_requests=cfg.rate_limit_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )
    return SecurityAndAuthMiddleware(starlette_app, cfg, limiter)
