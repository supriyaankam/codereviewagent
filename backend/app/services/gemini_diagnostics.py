"""Safe metadata extraction for Gemini provider failures."""

import re
from typing import Any


_SAFE_LABEL = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
_SAFE_MODEL = re.compile(r"[A-Za-z0-9._:/-]{1,120}")


def sanitize_provider_error_message(
    message: Any,
    *,
    source_code: str = "",
    prompt: str = "",
) -> str:
    if not isinstance(message, str) or not message.strip():
        return "provider message unavailable"

    sanitized = message
    for request_text in (prompt, source_code):
        if request_text:
            sanitized = sanitized.replace(request_text, "[request content redacted]")
    for source_line in source_code.splitlines():
        source_line = source_line.strip()
        if len(source_line) >= 3:
            sanitized = sanitized.replace(source_line, "[source line redacted]")

    sanitized = re.sub(r"```.*?```", "[content redacted]", sanitized, flags=re.DOTALL)
    sanitized = re.sub(
        r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*",
        "[credential redacted]",
        sanitized,
    )
    sanitized = re.sub(r"\bgsk_[A-Za-z0-9_-]+\b", "[credential redacted]", sanitized)
    sanitized = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "[credential redacted]", sanitized)
    sanitized = re.sub(
        r"(?i)\b(?:[A-Z0-9_]*API[_-]?KEY|authorization|access[_ -]?token|password)"
        r"\b\s*[:=]\s*[^\s,;]+",
        "[credential redacted]",
        sanitized,
    )
    sanitized = re.sub(
        r"""(?is)(["']?(?:messages|prompt|content|response|source_code)["']?\s*[:=]\s*)"""
        r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\[.*?\]|\{.*?\})""",
        r"\1[content redacted]",
        sanitized,
    )
    sanitized = " ".join(sanitized.split())
    return sanitized[:400] or "provider message unavailable"


def _safe_label(value: Any) -> str:
    if isinstance(value, bool):
        return "unavailable"
    if isinstance(value, int):
        return str(value) if 0 <= value <= 9999 else "unavailable"
    if isinstance(value, str) and _SAFE_LABEL.fullmatch(value):
        return value
    return "unavailable"


def _error_body(exc: Exception) -> dict[str, Any]:
    details = getattr(exc, "details", None)
    if not isinstance(details, dict):
        return {}
    error = details.get("error", details)
    return error if isinstance(error, dict) else {}


def _error_category(http_status: Any, provider_code: str, message: Any) -> str:
    status = provider_code.upper()
    normalized_message = message.lower() if isinstance(message, str) else ""

    if http_status == 429 or status in {"RESOURCE_EXHAUSTED", "QUOTA_EXCEEDED"}:
        return "quota_or_rate_limit"
    if http_status == 401 or status == "UNAUTHENTICATED":
        return "authentication"
    if http_status == 403 or status == "PERMISSION_DENIED":
        return "permission_or_authentication"
    if http_status in {500, 502, 503, 504}:
        return "service_unavailable"
    if (
        status in {"MODEL_NOT_FOUND", "MODEL_NOT_SUPPORTED"}
        or (
            "model" in normalized_message
            and any(
                term in normalized_message
                for term in ("not found", "invalid", "unsupported")
            )
        )
    ):
        return "invalid_model"
    if http_status == 400 or status == "INVALID_ARGUMENT":
        return "malformed_request"
    return "unknown"


def gemini_error_diagnostics(
    exc: Exception,
    *,
    model: str,
    source_code: str,
    prompt: str,
) -> dict[str, str]:
    """Return bounded, non-secret Gemini error metadata; never stringify the exception."""
    body = _error_body(exc)
    http_status = getattr(exc, "code", None)
    if not isinstance(http_status, int) or isinstance(http_status, bool):
        response = getattr(exc, "response", None)
        http_status = getattr(response, "status_code", None)
    if not isinstance(http_status, int) or isinstance(http_status, bool):
        http_status = None

    provider_code = _safe_label(body.get("status") or getattr(exc, "status", None))
    provider_error_code = _safe_label(body.get("code"))
    raw_message = getattr(exc, "message", None)
    if not isinstance(raw_message, str):
        raw_message = body.get("message")

    safe_model = model if isinstance(model, str) and _SAFE_MODEL.fullmatch(model) else "unavailable"
    return {
        "http_status": str(http_status) if http_status is not None else "unavailable",
        "provider_code": provider_code,
        "provider_error_code": provider_error_code,
        "provider_category": _error_category(http_status, provider_code, raw_message),
        "message": sanitize_provider_error_message(
            raw_message,
            source_code=source_code,
            prompt=prompt,
        ),
        "model": safe_model,
    }


def normalize_finish_reason(value: Any) -> str:
    name = getattr(value, "name", None)
    normalized = name if isinstance(name, str) else value
    if isinstance(normalized, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", normalized):
        return normalized.upper()
    return "UNKNOWN"
