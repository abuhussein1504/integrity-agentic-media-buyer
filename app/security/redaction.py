"""Hide secrets and personal data in logs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"

# Keys representing numeric token usage counters rather than secret credentials.
_NON_SECRET_TOKEN_KEYS = frozenset(
    {
        "token_count",
        "token_limit",
        "tokens",
        "total_tokens",
        "prompt_tokens",
        "completion_tokens",
        "max_tokens",
        "tokens_used",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
    }
)

_SENSITIVE_KEY_RE = re.compile(
    r"(?:^|_)(?:"
    r"password|passwd|pwd|app_password|wp_app_password|application_password"
    r"|secret|client_secret|app_secret|signing_secret|webhook_secret"
    r"|api_key|apikey|access_key|private_key|signing_key|encryption_key|master_key"
    r"|token|access_token|refresh_token|id_token|invite_token|bot_token|csrf_token|auth_token"
    r"|authorization|proxy_authorization|cookie|set_cookie|bearer|credential|credentials"
    r")(?:_|$)",
    re.IGNORECASE,
)

# 0. Multiline PEM / SSH private key blocks
_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)

# 1. Credentialed URLs: scheme://user:pass@host -> scheme://[REDACTED]@host
_CREDENTIALED_URL_RE = re.compile(
    r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@?#]+:[^/\s@?#]+)(@)",
)

# 2. HTTP Authorization / Proxy-Authorization headers
_AUTH_HEADER_RE = re.compile(
    r"(\b(?:Proxy-)?Authorization\s*:\s*)(?:(Bearer|Basic|Digest|Token)\s+)?([^\r\n]+)",
    re.IGNORECASE,
)

# 3. Standalone Bearer token (e.g., in log snippets without the full header name)
_BEARER_RE = re.compile(
    r"(\bBearer\s+)([A-Za-z0-9._~+/=-]{8,})",
    re.IGNORECASE,
)

# 4. Well-known API key / token formats
_KNOWN_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # OpenAI / Anthropic / generic sk-* keys
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    # Groq API keys
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
    # Google API keys
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    # GitHub classic & fine-grained tokens
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    # Slack tokens
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    # AWS access key IDs
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    # Telegram bot tokens (e.g. 123456789:ABCdef...)
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
    # JWTs (three base64url segments starting with eyJ)
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    # WordPress Application Passwords (6 groups of 4 chars with mixed case or digits)
    re.compile(
        r"\b(?=(?:[A-Za-z0-9]{4}\s){5}[A-Za-z0-9]{4}\b)"
        r"(?=.*\d|[A-Z].*[a-z]|[a-z].*[A-Z])"
        r"[A-Za-z0-9]{4}(?:\s[A-Za-z0-9]{4}){5}\b"
    ),
)

# 5. Generic key-value secrets in text (e.g. api_key=abc, password: "secret",
#    wp_app_password: "abcd efgh ijkl mnop qrst uvwx")
_KV_SECRET_RE = re.compile(
    r"(?P<prefix>"
    r"[\"']?\b(?:wp_app_password|app_password|application_password"
    r"|api[_-]?key|apikey|access[_-]?key|private[_-]?key"
    r"|client[_-]?secret|signing[_-]?secret|webhook[_-]?secret|secret"
    r"|access[_-]?token|refresh[_-]?token|id[_-]?token|invite[_-]?token|bot[_-]?token"
    r"|auth[_-]?token|csrf[_-]?token|token"
    r"|password|passwd|pwd"
    r"|cookie|set-cookie)\b[\"']?"
    r"\s*(?:=|:)\s*)"
    r"(?P<quote>[\"']?)"
    r"(?P<value>"
    r"(?:[A-Za-z0-9]{4}(?:\s[A-Za-z0-9]{4}){5})"
    r"|[^\"'\s,;}\]]+"
    r")"
    r"(?P=quote)",
    re.IGNORECASE,
)

# 6. PII: Email addresses
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# 7. PII: Phone numbers (international or North American/grouped formats)
# Uses digit-count validation in the replacement callback to avoid redacting
# dates (e.g. 2026-12-27), versions, or short numbers.
_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9/.-])"
    r"(?:\+\d{1,3}[\s.-]?)?"
    r"(?:\(\d{2,4}\)[\s.-]?|\d{2,4}[\s.-])"
    r"\d{3,4}[\s.-]\d{3,4}"
    r"(?:[\s.-]\d{1,4})?"
    r"(?![A-Za-z0-9/.-])"
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_sensitive_key(key: str) -> bool:
    """Return True if *key* names a secret, credential, token, or auth header."""
    normalized = key.strip().lower().replace("-", "_")
    if not normalized:
        return False
    if normalized in _NON_SECRET_TOKEN_KEYS or normalized.endswith("_tokens"):
        return False
    return bool(_SENSITIVE_KEY_RE.search(normalized))


def _replace_kv_secret(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    quote = match.group("quote")
    # Preserve benign numeric token counters such as token=123? No, keep key=token strict;
    # non-secret counters like max_tokens/token_count do not match _KV_SECRET_RE.
    return f"{prefix}{quote}{REDACTED}{quote}"


def _replace_auth_header(match: re.Match[str]) -> str:
    header_prefix = match.group(1)
    scheme = match.group(2)
    if scheme:
        return f"{header_prefix}{scheme} {REDACTED}"
    return f"{header_prefix}{REDACTED}"


def _replace_phone(match: re.Match[str]) -> str:
    raw = match.group(0)
    if _ISO_DATE_RE.match(raw):
        return raw
    digits = sum(ch.isdigit() for ch in raw)
    if 9 <= digits <= 15 or (raw.startswith("+") and 7 <= digits <= 15):
        return REDACTED
    return raw


def redact_text(text: str) -> str:
    """Redact secrets, credentials, and common PII from a plain text string."""
    if not text:
        return text

    result = _PRIVATE_KEY_BLOCK_RE.sub(REDACTED, text)
    result = _CREDENTIALED_URL_RE.sub(rf"\1{REDACTED}\3", result)
    result = _AUTH_HEADER_RE.sub(_replace_auth_header, result)
    result = _BEARER_RE.sub(rf"\1{REDACTED}", result)

    for pattern in _KNOWN_SECRET_PATTERNS:
        result = pattern.sub(REDACTED, result)

    result = _KV_SECRET_RE.sub(_replace_kv_secret, result)
    result = _EMAIL_RE.sub(REDACTED, result)
    result = _PHONE_RE.sub(_replace_phone, result)
    return result


def redact_data(value: Any, *, _seen: set[int] | None = None) -> Any:
    """Recursively redact secrets and PII in nested mappings, sequences, and strings.

    Returns a new structure without mutating the original input object.
    """
    if isinstance(value, str):
        return redact_text(value)

    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        seen = set() if _seen is None else _seen
        obj_id = id(value)
        if obj_id in seen:
            return REDACTED
        seen.add(obj_id)
        try:
            if isinstance(value, Mapping):
                return {
                    k: (
                        REDACTED
                        if isinstance(k, str) and _is_sensitive_key(k)
                        else redact_data(v, _seen=seen)
                    )
                    for k, v in value.items()
                }
            if isinstance(value, list):
                return [redact_data(item, _seen=seen) for item in value]
            if isinstance(value, tuple):
                return tuple(redact_data(item, _seen=seen) for item in value)
            if isinstance(value, frozenset):
                return frozenset(redact_data(item, _seen=seen) for item in value)
            return {redact_data(item, _seen=seen) for item in value}
        finally:
            seen.remove(obj_id)

    return value
