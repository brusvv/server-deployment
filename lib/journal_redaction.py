"""Best-effort redaction for free-text journal fields.

Only credential-shaped values with contextual markers are redacted. This is
not a general secret detector and cannot identify arbitrary unknown secrets.
"""
from __future__ import annotations

import re

REDACTED = "[REDACTED]"
_QUOTED = r"""(?:"[^"\r\n]*"|'[^'\r\n]*')"""
_UNQUOTED = r"""[^\s,;\]\[()<>\"']+"""
_VALUE = rf"(?:{_QUOTED}|{_UNQUOTED})"

def _redact_authorization(match: re.Match) -> str:
    prefix, scheme = match.group(1), match.group(2)
    if scheme:
        return f"{prefix}{scheme} {REDACTED}"
    return f"{prefix}{REDACTED}"


_PATTERNS = (
    # Preserve PEM delimiters and surrounding diagnostic text.
    (re.compile(
        r"(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)(.*?)(-----END [A-Z0-9 ]*PRIVATE KEY-----)",
        re.I | re.S,
    ), rf"\1{REDACTED}\3"),
    # Keep recognized Bearer/Basic schemes and trailing diagnostics. Unknown
    # Authorization schemes are redacted through the semicolon boundary.
    (re.compile(
        r"(?im)(\b(?:authorization|proxy-authorization)\b\s*:\s*)(?:(Bearer|Basic)\s+[^\s,;]+|[^;\r\n]+)"
    ), _redact_authorization),
    # Cookie headers may contain several credentials; redact the complete field.
    (re.compile(r"(?im)(\b(?:cookie|set-cookie)\b\s*:\s*)([^\r\n]+)"),
     rf"\1{REDACTED}"),
    # Single-value credential headers; preserve following diagnostic fields.
    (re.compile(
        rf"(?im)(\b(?:x-auth|x-authentication|x-auth-token|x-api-key|x-api-token|x-access-token|x-client-token|x-client-secret|x-subscription-token|x-subscription-secret|x-remnawave-token|x-remnawave-api-token|x-secret-key|api-key|x-amz-security-token)\b\s*:\s*)(?:(Bearer|Basic)\s+)?({_VALUE})"
    ), rf"\1\2 {REDACTED}"),
    # Authorization tokens in prose and standalone Bearer/Basic credentials.
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*"), f"Bearer {REDACTED}"),
    (re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/]+=*"), f"Basic {REDACTED}"),
    # Named declarations, including "password is value" and quoted values with spaces.
    (re.compile(
        rf"(?i)(\b[\w.-]*(?:password|passwd|passphrase|secret|token|credential|api[_-]?key|access[_-]?key|client[_-]?secret|auth[_-]?key)[\w.-]*\b\s*(?::|=|\bis\b)\s*)({_VALUE})"
    ), rf"\1{REDACTED}"),
    # CLI options.
    (re.compile(
        rf"(?i)(--[\w-]*(?:password|passwd|secret|token|key|credential)[\w-]*\s+)({_VALUE})"
    ), rf"\1{REDACTED}"),
    # JWT compact serialization.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b"), REDACTED),
    # URL userinfo; preserve scheme, host, path and query.
    (re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)([^/@\s:]+(?::[^/@\s]*)?@)"), rf"\1{REDACTED}@"),
    # Token-like segments in common subscription URL paths.
    (re.compile(
        r"(?i)(https?://[^\s/?#]+/(?:sub|subscription|subscribe|s|api/sub|api/subscription)/)([A-Za-z0-9._~-]{12,})(?=([/?#\s;,]|$))"
    ), rf"\1{REDACTED}"),
    # Recognized provider/API credential prefixes.
    (re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk_live_[A-Za-z0-9]{16,}|rk_live_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16})\b"
    ), REDACTED),
)


def redact_free_text(value: object, *, limit: int) -> str:
    """Redact recognized credentials, normalize controls and bound output.

    The result is idempotent at the length boundary: if truncation leaves one
    trailing separator, a subsequent read-back pass preserves that byte rather
    than shrinking the field by another character.
    """
    if not isinstance(value, str):
        raise TypeError("journal free-text field must be text")
    if type(limit) is not int or limit < 1:
        raise ValueError("redaction limit must be a positive integer")
    text = value
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    normalized = re.sub(
        r"\s+", " ",
        "".join(ch if ch.isprintable() else " " for ch in text),
    ).lstrip()
    if len(normalized) >= limit:
        return normalized[:limit]
    return normalized.rstrip()


def has_safe_context(value: object) -> bool:
    """Return whether text contains meaningful non-credential context.

    Used for operator evidence/recovery notes. A note consisting only of a
    redacted credential declaration, such as password=[REDACTED], is not
    useful evidence and must not be accepted as such.
    """
    if not isinstance(value, str):
        return False
    candidate = value.replace(REDACTED, "")
    candidate = re.sub(
        r"(?i)\b(?:password|passwd|passphrase|secret|token|credential|api[_-]?key|"
        r"access[_-]?key|client[_-]?secret|auth[_-]?key)\b\s*(?::|=|\bis\b)\s*",
        "",
        candidate,
    )
    candidate = re.sub(
        r"(?i)\b(?:authorization|proxy-authorization|cookie|set-cookie|"
        r"x-[a-z0-9-]*(?:auth|token|key|secret)[a-z0-9-]*|api-key)\b\s*:\s*",
        "",
        candidate,
    )
    return bool(re.sub(r"[\W_]+", "", candidate))
