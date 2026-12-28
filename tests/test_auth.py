"""Authentication tests for API keys, Firebase ID token verification, and header handling."""

from __future__ import annotations

import httpx
import pytest

from mrbunny_mcp.auth import (
    AuthContext,
    authenticate_http_headers,
    extract_bearer_token,
    require_firebase_token,
)
from mrbunny_mcp.config import Settings
from mrbunny_mcp.errors import AuthenticationError, FeatureDisabledError


def _mock_firebase_client(status_code: int, payload: dict) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "identitytoolkit.googleapis.com" in str(request.url)
        return httpx.Response(status_code, json=payload)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_extract_bearer_token() -> None:
    assert extract_bearer_token("Bearer my-token") == "my-token"
    assert extract_bearer_token("bearer   spaced ") == "spaced"
    assert extract_bearer_token("Basic abc") == ""
    assert extract_bearer_token(None) == ""


async def test_api_key_authentication_succeeds_and_forwards_firebase_token() -> None:
    settings = Settings(auth_required=True, mcp_api_key="super-secret-test-key")
    ctx = await authenticate_http_headers(
        {
            "Authorization": "Bearer super-secret-test-key",
            "X-MrBunny-Firebase-Token": "fb-user-token-123",
        },
        settings,
    )
    assert ctx.authenticated is True
    assert ctx.auth_method == "api_key"
    assert ctx.firebase_id_token == "fb-user-token-123"


async def test_api_key_authentication_rejects_wrong_key() -> None:
    settings = Settings(auth_required=True, mcp_api_key="super-secret-test-key")
    with pytest.raises(AuthenticationError):
        await authenticate_http_headers({"Authorization": "Bearer wrong-key"}, settings)


async def test_auth_required_without_any_configured_method_returns_503() -> None:
    settings = Settings(auth_required=True, mcp_api_key="", firebase_api_key="")
    with pytest.raises(FeatureDisabledError):
        await authenticate_http_headers({}, settings)


async def test_firebase_id_token_verification_succeeds() -> None:
    settings = Settings(auth_required=True, firebase_api_key="fake-web-key")
    async with _mock_firebase_client(
        200, {"users": [{"localId": "uid-42", "displayName": "Bunny User"}]}
    ) as client:
        ctx = await authenticate_http_headers(
            {"Authorization": "Bearer valid-fb-jwt"},
            settings,
            http_client=client,
        )
    assert ctx.authenticated is True
    assert ctx.auth_method == "firebase"
    assert ctx.user_id == "uid-42"
    assert ctx.firebase_id_token == "valid-fb-jwt"
    assert ctx.client_key == "uid:uid-42"


async def test_firebase_id_token_verification_rejects_expired_token() -> None:
    settings = Settings(auth_required=True, firebase_api_key="fake-web-key")
    async with _mock_firebase_client(400, {"error": {"message": "INVALID_ID_TOKEN"}}) as client:
        with pytest.raises(AuthenticationError):
            await authenticate_http_headers(
                {"Authorization": "Bearer expired-fb-jwt"},
                settings,
                http_client=client,
            )


def test_require_firebase_token_raises_when_missing() -> None:
    with pytest.raises(AuthenticationError, match="Firebase ID token"):
        require_firebase_token(AuthContext(authenticated=True, auth_method="api_key"))
