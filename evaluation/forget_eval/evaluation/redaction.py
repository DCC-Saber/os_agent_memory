from __future__ import annotations

import re
from typing import Any


SENSITIVE_KEYWORDS = (
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "password",
    "private_key",
    "secret",
    "token",
)

SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^'\"\s,;}]+"),
)


def redact_for_judge(value: Any, *, max_string_length: int = 500) -> Any:
    """Return a judge-safe copy of task or trajectory data."""
    return _redact(value, max_string_length=max_string_length)


def _redact(value: Any, *, max_string_length: int) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _is_sensitive_key(key_text):
                redacted[key_text] = "[REDACTED]"
            else:
                redacted[key_text] = _redact(item, max_string_length=max_string_length)
        return redacted

    if isinstance(value, (list, tuple)):
        return [_redact(item, max_string_length=max_string_length) for item in value]

    if isinstance(value, str):
        text = value
        for pattern in SECRET_PATTERNS:
            text = pattern.sub("[REDACTED]", text)
        if len(text) > max_string_length:
            return f"{text[:max_string_length]}...[TRUNCATED]"
        return text

    return value


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower()
    return any(keyword in normalized for keyword in SENSITIVE_KEYWORDS)
