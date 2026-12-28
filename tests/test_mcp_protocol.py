"""End-to-end MCP protocol tests using the official MCP client over Streamable HTTP."""

from __future__ import annotations

import json
import socket
import threading
import time

import httpx
import httpx2
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mrbunny_mcp.client import MrBunnyClient
from mrbunny_mcp.config import Settings
from mrbunny_mcp.server import create_http_app

API_KEY = "test-mcp-api-key-value"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_mock_backend() -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "en.wikipedia.org":
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "index": 1,
                                "title": "Model Context Protocol",
                                "fullurl": "https://en.wikipedia.org/wiki/Model_Context_Protocol",
                                "extract": "MCP is an open protocol for connecting AI models to tools.",
                            }
                        ]
                    }
                },
            )
        if request.url.path == "/api/chat":
            return httpx.Response(
                200,
                json={
                    "reply": "Hello from MrBunnyAI!",
                    "sources": [],
                },
            )
        if request.url.path == "/api/image":
            return httpx.Response(
                200,
                json={
                    "message": "Here's the picture!",
                    "image": "data:image/png;base64,iVBORw0KGgo=",
                },
            )
        if request.url.path == "/api/music":
            body = json.loads(request.content)
            if body["action"] == "create":
                return httpx.Response(200, json={"taskId": "music-task-999"})
            return httpx.Response(
                200,
                json={"status": "PROCESSING"},
            )
        return httpx.Response(404, json={"error": "Not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def live_mcp_server():
    port = _free_port()
    settings = Settings(
        mrbunny_api_base_url="https://mrbunnyai.example.test",
        host="127.0.0.1",
        port=port,
        mcp_path="/mcp",
        auth_required=True,
        mcp_api_key=API_KEY,
        allowed_hosts=("127.0.0.1", "localhost"),
        rate_limit_requests=50,
        rate_limit_window_seconds=60,
        ocr_enabled=False,
        stateless_http=True,
    )
    mock_http = _make_mock_backend()
    client = MrBunnyClient(settings, http_client=mock_http)
    app = create_http_app(settings, client=client)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    with httpx.Client(trust_env=False, timeout=0.5) as probe:
        while time.time() < deadline:
            try:
                r = probe.get(f"{base_url}/health")
                if r.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            server.should_exit = True
            raise RuntimeError("Local MCP test server failed to start.")

    yield base_url

    server.should_exit = True
    thread.join(timeout=5)


async def test_health_and_http_auth_enforcement(live_mcp_server: str) -> None:
    async with httpx.AsyncClient(trust_env=False) as http:
        root_json = await http.get(f"{live_mcp_server}/", headers={"Accept": "application/json"})
        assert root_json.status_code == 200
        assert root_json.json()["mcp_endpoint"] == "/mcp"

        root_html = await http.get(f"{live_mcp_server}/", headers={"Accept": "text/html"})
        assert root_html.status_code == 200
        assert "MrBunnyAI Official MCP Server" in root_html.text

        health = await http.get(f"{live_mcp_server}/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        no_auth = await http.post(f"{live_mcp_server}/mcp", json={})
        assert no_auth.status_code == 401
        assert no_auth.headers["x-content-type-options"] == "nosniff"

        bad_auth = await http.post(
            f"{live_mcp_server}/mcp",
            headers={"Authorization": "Bearer wrong-key"},
            json={},
        )
        assert bad_auth.status_code == 401


async def test_mcp_initialize_discovery_and_tool_calls(live_mcp_server: str) -> None:
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "X-MrBunny-Firebase-Token": "test-fb-token",
    }
    async with httpx2.AsyncClient(headers=headers, trust_env=False) as http_client:
        async with streamable_http_client(
            f"{live_mcp_server}/mcp", http_client=http_client
        ) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                assert init.server_info.name == "MrBunnyAI"

                tools_result = await session.list_tools()
                tool_names = {t.name for t in tools_result.tools}
                assert tool_names == {
                    "get_mrbunny_capabilities",
                    "search_wikipedia",
                    "ask_mrbunny",
                    "extract_text_from_image",
                    "generate_image",
                    "generate_music",
                }

                # 1. Capabilities
                caps = await session.call_tool("get_mrbunny_capabilities", {})
                assert caps.is_error is False
                caps_text = caps.content[0].text
                assert "generate_video" in caps_text
                assert "OCR_API_KEY" in caps_text

                # 2. Wikipedia search
                wiki = await session.call_tool("search_wikipedia", {"query": "MCP", "limit": 1})
                assert wiki.is_error is False
                assert "Model Context Protocol" in wiki.content[0].text

                # 3. ask_mrbunny
                chat = await session.call_tool("ask_mrbunny", {"question": "Hi MrBunny!"})
                assert chat.is_error is False
                assert "Hello from MrBunnyAI!" in chat.content[0].text

                # 4. OCR disabled truthfully
                ocr = await session.call_tool(
                    "extract_text_from_image",
                    {"image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"},
                )
                assert ocr.is_error is True
                assert "feature_unavailable" in ocr.content[0].text

                # 5. Image generation
                img = await session.call_tool("generate_image", {"prompt": "a cute bunny"})
                assert img.is_error is False
                assert "data:image/png;base64," in img.content[0].text

                # 6. Music generation (create + status)
                music = await session.call_tool(
                    "generate_music",
                    {"action": "create", "prompt": "upbeat chiptune"},
                )
                assert music.is_error is False
                assert "music-task-999" in music.content[0].text

                status = await session.call_tool(
                    "generate_music",
                    {"action": "status", "task_id": "music-task-999"},
                )
                assert status.is_error is False
                assert "PROCESSING" in status.content[0].text

                # 7. Tool validation error (missing query / empty question)
                invalid = await session.call_tool("search_wikipedia", {"query": ""})
                assert invalid.is_error is True


async def test_ask_mrbunny_guest_trial_allows_10_then_requires_token(
    live_mcp_server: str,
) -> None:
    from mrbunny_mcp import tools as tools_mod

    tools_mod._guest_chat_counts.clear()
    headers = {"Authorization": f"Bearer {API_KEY}"}
    async with httpx2.AsyncClient(headers=headers, trust_env=False) as http_client:
        async with streamable_http_client(
            f"{live_mcp_server}/mcp", http_client=http_client
        ) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for _ in range(10):
                    ok = await session.call_tool("ask_mrbunny", {"question": "Hello"})
                    assert ok.is_error is False
                blocked = await session.call_tool("ask_mrbunny", {"question": "Hello again"})
                assert blocked.is_error is True
                assert "authentication_error" in blocked.content[0].text
