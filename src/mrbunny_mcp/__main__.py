"""CLI entry point for MrBunnyAI Official MCP Server."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from .config import Settings
from .logging_config import configure_logging
from .server import create_http_app, create_mcp_server


def main() -> None:
    parser = argparse.ArgumentParser(description="MrBunnyAI Official MCP Server")
    parser.add_argument(
        "--transport",
        choices=("streamable-http", "stdio"),
        default="streamable-http",
        help="Transport protocol (default: streamable-http for remote HTTPS clients).",
    )
    parser.add_argument("--host", default=None, help="Bind host (overrides HOST env var).")
    parser.add_argument("--port", type=int, default=None, help="Bind port (overrides PORT env var).")
    args = parser.parse_args()

    settings = Settings.from_env()
    if args.host is not None:
        settings = settings.model_copy(update={"host": args.host})
    if args.port is not None:
        settings = settings.model_copy(update={"port": args.port})

    logger = configure_logging(settings.log_level)

    if args.transport == "stdio":
        logger.info("Starting MrBunnyAI MCP Server over stdio transport")
        server = create_mcp_server(settings)
        server.run(transport="stdio")
        return

    if settings.auth_required and not settings.has_server_auth_method():
        logging.getLogger("mrbunny_mcp").warning(
            "MCP_AUTH_REQUIRED=true but neither MCP_API_KEY nor FIREBASE_API_KEY is set. "
            "Requests to %s will return 503 until an auth method is configured.",
            settings.mcp_path,
        )

    app = create_http_app(settings)
    logger.info(
        "Starting MrBunnyAI MCP Server (Streamable HTTP) on http://%s:%d%s "
        "(stateless_http=%s, auth_required=%s)",
        settings.host,
        settings.port,
        settings.mcp_path,
        settings.stateless_http,
        settings.auth_required,
    )
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
