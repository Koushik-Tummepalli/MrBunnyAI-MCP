"""Typed environment configuration for MrBunnyAI MCP Server."""

from __future__ import annotations

import os
from urllib.parse import urlparse

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _parse_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ValueError(f"Expected integer environment value, got {value!r}") from exc


def _parse_float(value: str | None, default: float) -> float:
    if value is None or not value.strip():
        return default
    try:
        return float(value.strip())
    except ValueError as exc:
        raise ValueError(f"Expected numeric environment value, got {value!r}") from exc


class Settings(BaseModel):
    """Runtime settings loaded exclusively from environment variables."""

    # Upstream MrBunnyAI backend
    mrbunny_api_base_url: str = "https://mrbunnyai-koushiktummepalli.vercel.app"
    request_timeout_seconds: float = Field(default=45.0, gt=0, le=300)
    wikipedia_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    media_timeout_seconds: float = Field(default=90.0, gt=0, le=300)

    # Server & transport
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    mcp_path: str = "/mcp"
    stateless_http: bool = False
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    allowed_origins: tuple[str, ...] = ()

    # Authentication & security
    auth_required: bool = True
    mcp_api_key: str = ""
    firebase_api_key: str = ""
    default_firebase_id_token: str = ""

    # Rate limiting
    rate_limit_requests: int = Field(default=60, ge=1, le=10000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # Logging
    log_level: str = "INFO"

    # Capability toggles reflecting real backend readiness
    ocr_enabled: bool = False
    image_enabled: bool = True
    music_enabled: bool = True
    video_enabled: bool = False

    @field_validator("mrbunny_api_base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            raise ValueError("MRBUNNY_API_BASE_URL must be a valid http(s) URL.")
        # Allow http only for localhost/loopback testing.
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("MRBUNNY_API_BASE_URL must use https for non-local hosts.")
        return cleaned

    @field_validator("mcp_path")
    @classmethod
    def _validate_mcp_path(cls, value: str) -> str:
        cleaned = value.strip() or "/mcp"
        if not cleaned.startswith("/"):
            cleaned = "/" + cleaned
        return cleaned.rstrip("/") or "/mcp"

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        upper = value.strip().upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            return "INFO"
        return upper

    @field_validator("allowed_origins")
    @classmethod
    def _normalize_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(v.rstrip("/") for v in values)

    def has_server_auth_method(self) -> bool:
        """Return True if at least one MCP endpoint auth method is configured."""
        return bool(self.mcp_api_key or self.firebase_api_key)

    @classmethod
    def from_env(cls, *, load_dotenv_file: bool = True) -> "Settings":
        if load_dotenv_file:
            load_dotenv(override=False)
        return cls(
            mrbunny_api_base_url=os.getenv(
                "MRBUNNY_API_BASE_URL",
                "https://mrbunnyai-koushiktummepalli.vercel.app",
            ),
            request_timeout_seconds=_parse_float(
                os.getenv("MRBUNNY_REQUEST_TIMEOUT_SECONDS"), 45.0
            ),
            wikipedia_timeout_seconds=_parse_float(
                os.getenv("WIKIPEDIA_TIMEOUT_SECONDS"), 10.0
            ),
            media_timeout_seconds=_parse_float(
                os.getenv("MEDIA_REQUEST_TIMEOUT_SECONDS"), 90.0
            ),
            host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_parse_int(os.getenv("PORT"), 8000),
            mcp_path=os.getenv("MCP_PATH", "/mcp"),
            stateless_http=_parse_bool(os.getenv("MCP_STATELESS_HTTP"), False),
            allowed_hosts=_parse_csv(os.getenv("MCP_ALLOWED_HOSTS"))
            or ("localhost", "127.0.0.1"),
            allowed_origins=_parse_csv(os.getenv("ALLOWED_ORIGINS")),
            auth_required=_parse_bool(os.getenv("MCP_AUTH_REQUIRED"), True),
            mcp_api_key=os.getenv("MCP_API_KEY", "").strip(),
            firebase_api_key=os.getenv("FIREBASE_API_KEY", "").strip(),
            default_firebase_id_token=os.getenv("MRBUNNY_FIREBASE_ID_TOKEN", "").strip(),
            rate_limit_requests=_parse_int(os.getenv("RATE_LIMIT_REQUESTS"), 60),
            rate_limit_window_seconds=_parse_int(
                os.getenv("RATE_LIMIT_WINDOW_SECONDS"), 60
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            ocr_enabled=_parse_bool(os.getenv("MRBUNNY_OCR_ENABLED"), False),
            image_enabled=_parse_bool(os.getenv("MRBUNNY_IMAGE_ENABLED"), True),
            music_enabled=_parse_bool(os.getenv("MRBUNNY_MUSIC_ENABLED"), True),
            video_enabled=_parse_bool(os.getenv("MRBUNNY_VIDEO_ENABLED"), False),
        )
