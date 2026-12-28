"""Logging setup with automatic redaction of credentials and tokens."""

from __future__ import annotations

import logging
import re
import sys

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
    re.compile(r"(sk-[A-Za-z0-9\-_]{10,})"),
    re.compile(r"(sksonauto_[A-Za-z0-9\-_]{10,})"),
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+)"),  # JWTs
    re.compile(r"([?&](?:key|apikey|api_key|token)=)[^&\s]+", re.IGNORECASE),
]


def redact_secrets(text: str) -> str:
    """Redact common API keys, Bearer headers, and JWT tokens from log strings."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups == 1:
            first_group = pattern.pattern
            if first_group.startswith("(Bearer") or first_group.startswith("([?&]"):
                cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
            else:
                cleaned = pattern.sub("[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips secrets from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(arg) if isinstance(arg, str) else arg for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configure root logging safely for stdout/stderr MCP server operation."""
    resolved_level = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    )
    handler.addFilter(SecretRedactingFilter())

    root = logging.getLogger()
    root.setLevel(resolved_level)
    root.handlers.clear()
    root.addHandler(handler)

    # Keep verbose third-party loggers tidy.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    return logging.getLogger("mrbunny_mcp")
