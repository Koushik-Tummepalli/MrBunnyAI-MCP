"""Live integration tests against real external APIs.

Run with: pytest -m live
"""

from __future__ import annotations

import os

import httpx
import pytest

from mrbunny_mcp.client import MrBunnyClient
from mrbunny_mcp.config import Settings
from mrbunny_mcp.errors import AuthenticationError

pytestmark = pytest.mark.live


async def test_live_wikipedia_search() -> None:
    settings = Settings(auth_required=False)
    client = MrBunnyClient(settings)
    results = await client.search_wikipedia("Model Context Protocol", limit=2)
    assert len(results) >= 1
    assert all(r["url"].startswith("https://en.wikipedia.org/wiki/") for r in results)
    assert all(r["extract"] for r in results)


async def test_live_mrbunny_backend_enforces_firebase_auth() -> None:
    settings = Settings(auth_required=False)
    client = MrBunnyClient(settings)
    with pytest.raises(AuthenticationError):
        await client.ask_mrbunny(
            question="Hello MrBunny",
            firebase_id_token="invalid-test-token",
        )


async def test_live_mrbunny_chat_with_real_firebase_token() -> None:
    token = os.getenv("MRBUNNY_TEST_FIREBASE_TOKEN", "").strip()
    if not token:
        pytest.skip("Set MRBUNNY_TEST_FIREBASE_TOKEN to test authenticated live /api/chat.")
    settings = Settings(auth_required=False)
    client = MrBunnyClient(settings)
    result = await client.ask_mrbunny(
        question="Say hi in one short sentence.",
        firebase_id_token=token,
    )
    assert result["reply"]


async def test_live_mrbunny_backend_reachable() -> None:
    base_url = Settings().mrbunny_api_base_url
    async with httpx.AsyncClient(timeout=10.0) as http:
        res = await http.get(base_url)
    assert res.status_code == 200
