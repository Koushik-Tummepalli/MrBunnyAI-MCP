"""Tests for MrBunnyClient covering all endpoints, validation, and error handling."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from mrbunny_mcp.client import MrBunnyClient
from mrbunny_mcp.config import Settings
from mrbunny_mcp.errors import (
    AuthenticationError,
    BackendError,
    FeatureDisabledError,
    RateLimitError,
    ValidationError,
)

TINY_PNG = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


def _settings(**overrides) -> Settings:
    base = {
        "mrbunny_api_base_url": "https://mrbunnyai.example.test",
        "auth_required": False,
    }
    base.update(overrides)
    return Settings(**base)


async def test_ask_mrbunny_success_and_filters_source_urls() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        assert request.headers["authorization"] == "Bearer fb-tok"
        body = json.loads(request.content)
        assert body["wikipediaSearch"] is True
        assert body["messages"][-1] == {"role": "user", "content": "Who is Spider-Man?"}
        return httpx.Response(
            200,
            json={
                "reply": "Spider-Man is a superhero!",
                "sources": [
                    {
                        "title": "Spider-Man",
                        "url": "https://en.wikipedia.org/wiki/Spider-Man",
                    },
                    {
                        "title": "Bad",
                        "url": "javascript:alert(1)",
                    },
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        result = await client.ask_mrbunny(
            question="Who is Spider-Man?",
            firebase_id_token="fb-tok",
            wikipedia_search=True,
        )
    assert result["reply"] == "Spider-Man is a superhero!"
    assert result["sources"] == [
        {"title": "Spider-Man", "url": "https://en.wikipedia.org/wiki/Spider-Man"}
    ]


async def test_ask_mrbunny_validation_and_error_mapping() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "Rate limited."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        with pytest.raises(ValidationError):
            await client.ask_mrbunny(question="   ", firebase_id_token="fb-tok")
        with pytest.raises(RateLimitError, match="Rate limited"):
            await client.ask_mrbunny(question="Hi", firebase_id_token="fb-tok")


async def test_backend_timeout_and_401_mapping() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        with pytest.raises(BackendError, match="timed out"):
            await client.ask_mrbunny(question="Hi", firebase_id_token="fb-tok")

    def unauth_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "Your sign-in expired."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(unauth_handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        with pytest.raises(AuthenticationError, match="expired"):
            await client.ask_mrbunny(question="Hi", firebase_id_token="fb-tok")


async def test_search_wikipedia_parses_and_orders_pages() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "en.wikipedia.org"
        assert request.url.params["gsrsearch"] == "Python"
        return httpx.Response(
            200,
            json={
                "query": {
                    "pages": [
                        {
                            "index": 2,
                            "title": "Python (programming language)",
                            "fullurl": "https://en.wikipedia.org/wiki/Python_(programming_language)",
                            "extract": "Python is a high-level programming language.",
                        },
                        {
                            "index": 1,
                            "title": "Python",
                            "fullurl": "https://en.wikipedia.org/wiki/Python",
                            "extract": "Python may refer to...",
                        },
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        pages = await client.search_wikipedia("Python", limit=2)
    assert len(pages) == 2
    assert pages[0]["title"] == "Python"
    assert pages[1]["title"] == "Python (programming language)"


async def test_extract_text_from_image_disabled_by_default() -> None:
    client = MrBunnyClient(_settings(ocr_enabled=False))
    with pytest.raises(FeatureDisabledError, match="OCR_API_KEY"):
        await client.extract_text_from_image(image_base64=TINY_PNG, firebase_id_token="fb-tok")


async def test_extract_text_from_image_when_enabled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/ocr"
        body = json.loads(request.content)
        assert body["image"] == TINY_PNG
        return httpx.Response(200, json={"text": "HELLO BUNNY"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MrBunnyClient(_settings(ocr_enabled=True), http_client=http)
        result = await client.extract_text_from_image(
            image_base64=f"data:image/png;base64,{TINY_PNG}",
            firebase_id_token="fb-tok",
        )
    assert result == {"text": "HELLO BUNNY"}


async def test_generate_image_validates_returned_data_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/image"
        return httpx.Response(
            200,
            json={"message": "Here's the picture!", "image": f"data:image/png;base64,{TINY_PNG}"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        result = await client.generate_image(prompt="a happy bunny", firebase_id_token="fb-tok")
    assert result["message"] == "Here's the picture!"
    assert result["image_data_url"].startswith("data:image/png;base64,")


async def test_generate_music_create_and_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["action"] == "create":
            return httpx.Response(200, json={"taskId": "task-12345"})
        return httpx.Response(
            200,
            json={"status": "SUCCESS", "audioUrl": "https://cdn.treblo.com/song.mp3"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MrBunnyClient(_settings(), http_client=http)
        created = await client.create_music(prompt="chill lo-fi beats", firebase_id_token="fb-tok")
        assert created["task_id"] == "task-12345"
        status = await client.get_music_status(task_id="task-12345", firebase_id_token="fb-tok")
        assert status["status"] == "SUCCESS"
        assert status["audio_url"] == "https://cdn.treblo.com/song.mp3"
