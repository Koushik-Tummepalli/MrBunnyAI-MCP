"""Unit tests for configuration, secret redaction, rate limiter, and input validation."""

from __future__ import annotations

import base64

import pytest

from mrbunny_mcp.client import _strip_and_validate_image_base64
from mrbunny_mcp.config import Settings
from mrbunny_mcp.errors import ValidationError
from mrbunny_mcp.logging_config import redact_secrets
from mrbunny_mcp.rate_limit import SlidingWindowRateLimiter

TINY_PNG = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


def test_settings_defaults_are_safe() -> None:
    cfg = Settings()
    assert cfg.auth_required is True
    assert cfg.ocr_enabled is False
    assert cfg.video_enabled is False
    assert cfg.mrbunny_api_base_url.startswith("https://")
    assert cfg.has_server_auth_method() is False


def test_settings_rejects_insecure_remote_http() -> None:
    with pytest.raises(ValueError, match="https"):
        Settings(mrbunny_api_base_url="http://example.com")


def test_settings_allows_localhost_http() -> None:
    cfg = Settings(mrbunny_api_base_url="http://127.0.0.1:3000/")
    assert cfg.mrbunny_api_base_url == "http://127.0.0.1:3000"


def test_redact_secrets_strips_tokens_and_keys() -> None:
    sample = (
        "Authorization: Bearer abc123.def456.ghi789 "
        "key=AIzaSyTestFakeKeyValue123456789012345 "
        "or=sk-or-v1-0123456789abcdef "
        "tr=sksonauto_0123456789abcdef "
        "url=https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=FAKEKEY123"
    )
    redacted = redact_secrets(sample)
    assert "abc123.def456.ghi789" not in redacted
    assert "AIzaSyTestFakeKeyValue123456789012345" not in redacted
    assert "sk-or-v1-0123456789abcdef" not in redacted
    assert "sksonauto_0123456789abcdef" not in redacted
    assert "FAKEKEY123" not in redacted
    assert "[REDACTED]" in redacted


def test_validate_image_accepts_raw_and_data_url_png() -> None:
    assert _strip_and_validate_image_base64(TINY_PNG) == TINY_PNG
    assert _strip_and_validate_image_base64(f"data:image/png;base64,{TINY_PNG}") == TINY_PNG


def test_validate_image_rejects_non_image_and_invalid_data() -> None:
    not_an_image = base64.b64encode(b"<html>not an image</html>").decode("ascii")
    with pytest.raises(ValidationError, match="Unsupported image format"):
        _strip_and_validate_image_base64(not_an_image)

    with pytest.raises(ValidationError, match="Only PNG, JPEG, WEBP, or GIF"):
        _strip_and_validate_image_base64("data:text/html;base64,PGh0bWw+")

    with pytest.raises(ValidationError):
        _strip_and_validate_image_base64("!!!not-base64!!!")


async def test_sliding_window_rate_limiter() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    ok1, _ = await limiter.allow("client-a")
    ok2, _ = await limiter.allow("client-a")
    ok3, retry = await limiter.allow("client-a")
    ok_other, _ = await limiter.allow("client-b")
    assert ok1 is True
    assert ok2 is True
    assert ok3 is False
    assert retry >= 1
    assert ok_other is True
