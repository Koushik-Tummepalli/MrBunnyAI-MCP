"""Authentication helpers supporting MCP API keys and Firebase ID tokens."""

from __future__ import annotations

import hmac
import logging
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from .config import Settings
from .errors import AuthenticationError, BackendError, FeatureDisabledError

logger = logging.getLogger("mrbunny_mcp.auth")

IDENTITY_TOOLKIT_LOOKUP_URL = "https://identitytoolkit.googleapis.com/v1/accounts:lookup"
FIREBASE_TOKEN_HEADER = "x-mrbunny-firebase-token"


@dataclass(frozen=True)
class AuthContext:
    """Per-request authentication state made available to MCP tools."""

    authenticated: bool = False
    auth_method: str = "none"
    firebase_id_token: str = ""
    user_id: str = ""
    client_key: str = "anonymous"


_current_auth: ContextVar[AuthContext] = ContextVar(
    "mrbunny_current_auth",
    default=AuthContext(),
)


def get_current_auth() -> AuthContext:
    return _current_auth.get()


def set_current_auth(ctx: AuthContext):
    return _current_auth.set(ctx)


def reset_current_auth(token) -> None:
    _current_auth.reset(token)


def extract_bearer_token(authorization_header: str | None) -> str:
    if not authorization_header:
        return ""
    parts = authorization_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def require_firebase_token(ctx: AuthContext | None = None) -> str:
    """Return the Firebase ID token for calling protected MrBunnyAI endpoints."""
    active = ctx or get_current_auth()
    token = active.firebase_id_token.strip()
    if not token:
        raise AuthenticationError(
            "A valid MrBunnyAI Firebase ID token is required for this tool. "
            "Pass it via 'Authorization: Bearer <FIREBASE_ID_TOKEN>' or "
            "'X-MrBunny-Firebase-Token' header."
        )
    if len(token) > 5000:
        raise AuthenticationError("The provided Firebase ID token is invalid.")
    return token


async def verify_firebase_id_token(
    id_token: str,
    firebase_api_key: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    timeout: float = 10.0,
) -> dict[str, str]:
    """Verify a Firebase ID token using Google Identity Toolkit."""
    if not id_token or len(id_token) > 5000:
        raise AuthenticationError("Invalid Firebase ID token.")
    if not firebase_api_key:
        raise FeatureDisabledError(
            "Firebase token verification is not configured on the MCP server."
        )

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout)
    try:
        response = await client.post(
            IDENTITY_TOOLKIT_LOOKUP_URL,
            params={"key": firebase_api_key},
            json={"idToken": id_token},
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        logger.warning("Firebase token verification network failure: %s", type(exc).__name__)
        raise BackendError(
            "Could not verify authentication right now. Please try again shortly."
        ) from exc
    finally:
        if owns_client:
            await client.aclose()

    if response.status_code != 200:
        raise AuthenticationError("Your sign-in token is invalid or expired.")

    try:
        data = response.json()
    except ValueError as exc:
        raise BackendError("Authentication service returned an invalid response.") from exc

    users = data.get("users") or []
    user = users[0] if users and isinstance(users[0], dict) else {}
    local_id = user.get("localId")
    if not isinstance(local_id, str) or not local_id:
        raise AuthenticationError("Your sign-in token is invalid or expired.")

    display_name = user.get("displayName")
    clean_name = display_name.strip()[:80] if isinstance(display_name, str) else ""
    return {"uid": local_id, "display_name": clean_name}


async def authenticate_http_headers(
    headers: dict[str, str],
    settings: Settings,
    *,
    client_ip: str = "unknown",
    http_client: httpx.AsyncClient | None = None,
) -> AuthContext:
    """Authenticate an incoming HTTP request using API key and/or Firebase ID token."""
    lower_headers = {k.lower(): v for k, v in headers.items()}
    bearer = extract_bearer_token(lower_headers.get("authorization"))
    forwarded_firebase = lower_headers.get(FIREBASE_TOKEN_HEADER, "").strip()

    # Check static MCP API key first (constant-time comparison).
    if settings.mcp_api_key and bearer and hmac.compare_digest(bearer, settings.mcp_api_key):
        fb_token = forwarded_firebase or settings.default_firebase_id_token
        return AuthContext(
            authenticated=True,
            auth_method="api_key",
            firebase_id_token=fb_token,
            user_id="",
            client_key="api_key",
        )

    # Check Firebase ID token verification when configured.
    candidate_firebase = bearer if bearer else forwarded_firebase
    if candidate_firebase and settings.firebase_api_key:
        profile = await verify_firebase_id_token(
            candidate_firebase,
            settings.firebase_api_key,
            http_client=http_client,
        )
        return AuthContext(
            authenticated=True,
            auth_method="firebase",
            firebase_id_token=candidate_firebase,
            user_id=profile["uid"],
            client_key=f"uid:{profile['uid']}",
        )

    # Auth not required (local dev or public read-only deployment).
    if not settings.auth_required:
        fb_token = candidate_firebase or settings.default_firebase_id_token
        return AuthContext(
            authenticated=False,
            auth_method="none",
            firebase_id_token=fb_token,
            user_id="",
            client_key=f"ip:{client_ip}",
        )

    # Auth required, but neither API key nor Firebase verification is configured.
    if not settings.has_server_auth_method():
        raise FeatureDisabledError(
            "Server authentication is enabled, but neither MCP_API_KEY nor "
            "FIREBASE_API_KEY is configured."
        )

    raise AuthenticationError(
        "Missing or invalid Authorization Bearer token."
    )
