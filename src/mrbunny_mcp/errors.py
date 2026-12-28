"""Structured, secret-safe error types for MrBunnyAI MCP Server."""

from __future__ import annotations


class MrBunnyMCPError(Exception):
    """Base error safe to surface to MCP clients."""

    code: str = "internal_error"
    status_code: int = 500

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code

    def to_public_dict(self) -> dict[str, str]:
        return {"error": self.message, "code": self.code}


class ValidationError(MrBunnyMCPError):
    """Raised when tool input fails validation."""

    code = "validation_error"
    status_code = 400


class AuthenticationError(MrBunnyMCPError):
    """Raised when a caller is missing or has invalid credentials."""

    code = "authentication_error"
    status_code = 401


class AuthorizationError(MrBunnyMCPError):
    """Raised when a caller is authenticated but not permitted."""

    code = "authorization_error"
    status_code = 403


class RateLimitError(MrBunnyMCPError):
    """Raised when a caller or upstream service rate-limits requests."""

    code = "rate_limited"
    status_code = 429


class FeatureDisabledError(MrBunnyMCPError):
    """Raised when a tool or backend capability is disabled/unavailable."""

    code = "feature_unavailable"
    status_code = 503


class BackendError(MrBunnyMCPError):
    """Raised when MrBunnyAI backend or upstream API fails."""

    code = "backend_error"
    status_code = 502
