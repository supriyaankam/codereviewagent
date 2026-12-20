"""
AI reviewer service — powered by Groq with Gemini as a backup provider.

Sends static analysis results + source code to the Groq API, falling back
to Gemini for eligible provider failures or exhausted grounding retries, and
parses a structured code review.

Security:
  - Provider API keys are read from environment variables only and are
    NEVER logged or included in responses.
  - Submitted code is NEVER executed — only embedded in a prompt string.

Fallback:
  - Groq remains primary. Gemini is attempted when Groq is unconfigured,
    encounters a provider failure, or exhausts grounding retries. Gemini uses
    the same grounding validation; static findings remain separate if both fail.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import math
import os
import re
from typing import Any

from groq import (
    Groq,
    AuthenticationError,
    RateLimitError,
    BadRequestError,
    APIError,
    APITimeoutError,
)
from google import genai
from app.analyzers.finding_identity import findings_equivalent
from app.analyzers.language_analyzer import (
    _parse_source,
    extract_statement_region,
    source_identifiers_by_line,
)
from app.services.gemini_diagnostics import (
    gemini_error_diagnostics,
    normalize_finish_reason,
    sanitize_provider_error_message,
)
from app.services.team_standard_analyzer import redact_credential_values

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

RISK_LEVELS     = ("critical", "high", "medium", "low", "info")
DEFAULT_MODEL   = "openai/gpt-oss-120b"   # most capable model available on this Groq account
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
MAX_TOKENS      = 4096
TEMPERATURE     = 0.2
MAX_CODE_CHARS  = 12_000
MAX_RESPONSE_ATTEMPTS = 2
DEFAULT_GEMINI_TIMEOUT_MS = 30_000
_ALLOWED_CATEGORIES = (
    "security", "quality", "naming", "unused", "complexity", "syntax", "style",
)
_ALLOWED_SOURCES = (
    "ast", "pylint", "bandit", "secrets", "syntax", "tree_sitter", "team_standard", "static", "ai",
)
_ALLOWED_CONFIDENCE = ("high", "medium", "low")
_REVIEW_ISSUE_FIELDS = (
    "severity", "category", "title", "explanation", "recommendation", "line",
    "source", "confidence", "beginner_explanation",
)
_BEGINNER_FIELDS = ("problem", "cause", "impact", "fix", "example", "concept")
_RISK_LEVEL_PROMPT = (
    "The `overall_risk` field MUST be exactly one of: critical, high, medium, low, info."
)
_AI_REVIEW_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "code_review_response",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "overall_risk": {"type": "string", "enum": list(RISK_LEVELS)},
                "summary": {"type": "string"},
                "issues": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "severity": {"type": "string", "enum": ["critical", "error", "warning", "info"]},
                            "category": {"type": "string", "enum": list(_ALLOWED_CATEGORIES)},
                            "title": {"type": "string"},
                            "explanation": {"type": "string"},
                            "recommendation": {"type": "string"},
                            "line": {"type": "integer"},
                            "source": {"type": "string", "enum": list(_ALLOWED_SOURCES)},
                            "confidence": {"type": "string", "enum": list(_ALLOWED_CONFIDENCE)},
                            "beginner_explanation": {
                                "type": "object",
                                "properties": {key: {"type": "string"} for key in _BEGINNER_FIELDS},
                                "required": list(_BEGINNER_FIELDS),
                                "additionalProperties": False,
                            },
                        },
                        "required": list(_REVIEW_ISSUE_FIELDS),
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["overall_risk", "summary", "issues"],
            "additionalProperties": False,
        },
    },
}
_SEVERITY_ALIASES = {
    "high": "error",
    "medium": "warning",
    "low": "warning",
}
_CATEGORY_ALIASES = {
    "general": "quality",
    "error-handling": "quality",
    "architecture": "quality",
    "performance": "quality",
}
_EXPLANATION_ALIASES = ("description",)
_RECOMMENDATION_ALIASES = ("suggested_fix", "fix")
_RATE_LIMIT_HEADERS = (
    "retry-after",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-requests",
    "x-ratelimit-reset-tokens",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
)
_NON_SYMBOL_REFERENCES = {
    "a", "an", "and", "are", "as", "be", "by", "can", "class", "code", "does",
    "for", "from", "function", "if", "in", "input", "is", "it", "line", "may",
    "method", "must", "name", "not", "of", "on", "or", "output", "result",
    "return", "should", "that", "the", "this", "to", "use", "value", "variable",
    "when", "while", "will", "with", "you",
    "nullptr", "null", "nil", "none", "true", "false", "delete", "new", "free",
    "malloc", "calloc", "realloc", "sizeof", "pointer", "reference", "dereference",
    "index", "bounds", "size", "empty", "front", "back", "top", "pop", "push",
    "int", "char", "bool", "float", "double", "void", "auto", "size_t", "ssize_t",
    "const", "static", "constexpr", "inline", "virtual", "override", "explicit",
    "main", "std", "string", "vector", "array", "deque", "list", "map", "set",
    "cout", "cin", "cerr", "endl", "printf", "scanf", "memcpy", "memset",
}
_STRING_LITERAL_NODE_TYPES = {
    "string", "string_literal", "raw_string_literal",
    "interpreted_string_literal", "encapsed_string", "line_string_literal",
}
_STRING_CONTENT_NODE_TYPES = {"string_content", "string_fragment"}
_STRING_REFERENCE_PATTERN = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


class _InvalidAIResponse(ValueError):
    def __init__(
        self,
        reason: str,
        field: str | None = None,
        detail: str | None = None,
        issue_index: int | None = None,
        cited_line: int | None = None,
        citation_line_candidates: tuple[int, ...] = (),
    ):
        super().__init__(reason)
        self.reason = reason
        self.field = field
        self.detail = detail
        self.issue_index = issue_index
        self.cited_line = cited_line
        self.citation_line_candidates = citation_line_candidates


# ── System prompt ─────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """\
You are an expert code reviewer embedded in a developer tool called Code Review Agent.
Your role is to analyse submitted source code and return a structured JSON review.

RULES:
1. Never execute, interpret, or simulate the submitted code.
2. Respond ONLY with valid JSON — no markdown fences, no prose outside the JSON object.
3. Be concise, precise, and actionable in every field.
   The "overall_risk" field MUST be exactly one of: critical, high, medium, low, info.
4. Do not invent issues that are not supported by the code you can see.
   When naming a function, variable, class, or property in an issue title or explanation,
   quote its exact identifier in backticks.
5. Each issue must have a unique, specific title.
6. CRITICAL: If the STATIC ANALYSIS RESULTS section contains issues, you MUST include ALL
   of them in your response. You may add your own additional issues, but you must NOT omit,
   ignore, or override any confirmed static-analysis finding. Preserve original line numbers.
7. CRITICAL: If static analysis found issues, overall_risk must be at minimum "medium".
   Do NOT return overall_risk="info" when static issues exist.
8. For syntax errors: explain them in plain English and show the exact line and column.
9. The "source" field must reflect where the issue originated:
   ast | pylint | bandit | secrets | syntax | tree_sitter | team_standard | static | ai
   Use exactly one of these values, in lowercase.
10. Use exactly one listed issue category. Map team-standard categories
    general, error-handling, architecture, and performance to quality.
11. Every issue MUST include every property shown in the output schema. Never omit a
    property or use null. "beginner_explanation" must contain all six string properties;
    use an empty string when a beginner explanation detail is not applicable.
    "line" must be a positive, 1-based line number identifying a nonblank source line directly
    involved in the finding. Blank lines count when numbering source lines. For a multi-line
    statement, cite a nonblank line within that same statement and name an exact identifier from
    the statement in the title or explanation. Do not cite an unrelated line. Do not use 0.

SEVERITY GUIDELINES — use these carefully:
- "critical": security vulnerabilities, syntax errors, code that will crash at runtime
- "error":    logic bugs, incorrect behavior, broken functionality
- "warning":  potential runtime problems, bad practices that could cause bugs
- "info":     optional style suggestions only — missing docstrings, type hints, naming style

CONFIDENCE:
- "high": directly supported by the code or a reproducible static-analysis finding
- "medium": plausible concern that depends on missing context or assumptions
- "low": speculative; only include when clearly labeled as uncertain
Never present a medium/low-confidence AI-only suggestion as a confirmed bug.
Static-analysis findings must keep their original source and use high confidence.

CLEAN CODE RULE:
If the code is functionally correct, has no security issues, no bugs, and no crashes:
- Set overall_risk to "info"
- You MAY include "info" severity style suggestions but keep them minimal (max 2)
- Do NOT manufacture warnings or errors just to have something to report
- It is perfectly acceptable to return 0 issues if the code is genuinely clean
- A print() call that is the intended output of a script is NOT a debugging issue
- Missing docstrings and type hints are optional style suggestions only — never warnings

OUTPUT SCHEMA (strict — no extra keys, no markdown):
{
  "overall_risk": "exactly one of critical|high|medium|low|info",
  "summary": "<2-4 sentences covering ALL issues found>",
  "issues": [
    {
      "severity":       "critical|error|warning|info",
      "category":       "security|quality|naming|unused|complexity|syntax|style",
      "title":          "<short descriptive title>",
      "explanation":    "<plain-English explanation of why this is a problem>",
      "recommendation": "<concrete fix, ideally with a short code example>",
      "line":           <positive integer identifying a source line>,
      "source":         "<ast|pylint|bandit|secrets|syntax|tree_sitter|team_standard|static|ai>",
      "confidence":     "high|medium|low",
      "beginner_explanation": {
        "problem": "<what is happening in simple English>",
        "cause": "<why it happens>",
        "impact": "<why the developer should care>",
        "fix": "<how to fix it in simple steps>",
        "example": "<short example when useful, otherwise empty>",
        "concept": "<relevant programming concept, otherwise empty>"
      }
    }
  ]
}
"""

# ── Groq client factory ───────────────────────────────────────────────────────

def _get_client() -> Groq | None:
    """Return a Groq client or None if the key is not configured."""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        logger.warning("[groq] GROQ_API_KEY is not set — AI review will be skipped.")
        return None
    # Never log the actual key value
    logger.info("[groq] API key configured")
    return Groq(api_key=api_key)


def _gemini_timeout_ms() -> int:
    """Return a bounded Gemini HTTP timeout in milliseconds."""
    try:
        configured = int(os.getenv("GEMINI_TIMEOUT_MS", str(DEFAULT_GEMINI_TIMEOUT_MS)))
    except (TypeError, ValueError):
        configured = DEFAULT_GEMINI_TIMEOUT_MS
    return min(120_000, max(1_000, configured))


def _get_gemini_client() -> Any | None:
    """Return a Gemini client or None if the key is not configured."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning("[gemini] GEMINI_API_KEY is not set — backup review is unavailable.")
        return None
    try:
        return genai.Client(api_key=api_key)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "[gemini] client initialization failed  error_type=%s",
            type(exc).__name__,
        )
        return None


def _rate_limit_diagnostics(exc: RateLimitError) -> tuple[Any, str, str, dict[str, str]]:
    body = exc.body if isinstance(exc.body, dict) else {}
    error_body = body.get("error", body)
    if not isinstance(error_body, dict):
        error_body = {}

    code = error_body.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"rate_limit_[a-z0-9_]{1,60}", code.lower()):
        code = None
    else:
        code = code.lower()

    message = error_body.get("message")
    quota_text = " ".join(
        value.lower().replace("_", " ")
        for value in (code, error_body.get("type"), error_body.get("param"), message)
        if isinstance(value, str)
    )
    quota_patterns = (
        (r"\brequests?\s*(?:per|/)\s*day\b|\bdaily\s+requests?\b|\brpd\b", "RPD"),
        (r"\btokens?\s*(?:per|/)\s*day\b|\bdaily\s+tokens?\b|\btpd\b", "TPD"),
        (r"\brequests?\s*(?:per|/)\s*minute\b|\brpm\b", "RPM"),
        (r"\btokens?\s*(?:per|/)\s*minute\b|\btpm\b", "TPM"),
    )
    quota = next(
        (
            label
            for pattern, label in quota_patterns
            if re.search(pattern, quota_text)
        ),
        "unspecified",
    )
    provider_error = f"code:{code}" if code else (
        f"message:rate limit ({quota})" if quota != "unspecified" else "unavailable"
    )

    response = getattr(exc, "response", None)
    response_headers = getattr(response, "headers", {})
    safe_headers = {}
    for name in _RATE_LIMIT_HEADERS:
        value = response_headers.get(name) if response_headers else None
        if not isinstance(value, str) or len(value) > 80:
            continue
        value = value.strip()
        if name.startswith("x-ratelimit-remaining"):
            if re.fullmatch(r"\d+", value):
                safe_headers[name] = value
            continue
        if (
            re.fullmatch(r"\d+(?:\.\d+)?", value)
            or re.fullmatch(r"(?:\d+(?:\.\d+)?[hms])+", value, re.IGNORECASE)
        ):
            safe_headers[name] = value
            continue
        if name == "retry-after":
            try:
                date_value = parsedate_to_datetime(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if date_value is None:
                continue
            safe_headers[name] = date_value.isoformat()

    return getattr(exc, "status_code", None), provider_error, quota, safe_headers


def _sanitize_provider_error_message(
    message: Any,
    *,
    code: str,
    prompt: str,
) -> str:
    return sanitize_provider_error_message(
        message,
        source_code=code,
        prompt=prompt,
    )


def _bad_request_diagnostics(
    exc: BadRequestError,
    *,
    code: str,
    prompt: str,
) -> tuple[Any, str, str, str]:
    body = exc.body if isinstance(exc.body, dict) else {}
    error_body = body.get("error", body)
    if not isinstance(error_body, dict):
        error_body = {}

    def safe_label(value: Any) -> str:
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,100}", value):
            return value
        return "unavailable"

    return (
        getattr(exc, "status_code", None),
        safe_label(error_body.get("code")),
        safe_label(error_body.get("param")),
        _sanitize_provider_error_message(
            error_body.get("message"),
            code=code,
            prompt=prompt,
        ),
    )


def _parse_retry_delay(value: str) -> int | None:
    try:
        seconds = float(value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except ValueError:
            try:
                retry_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                duration_parts = re.findall(r"(\d+(?:\.\d+)?)([hms])", value, re.IGNORECASE)
                if not duration_parts or "".join(
                    f"{amount}{unit}" for amount, unit in duration_parts
                ).lower() != value.replace(" ", "").lower():
                    return None
                units = {"h": 3600, "m": 60, "s": 1}
                seconds = sum(float(amount) * units[unit.lower()] for amount, unit in duration_parts)
            else:
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
        else:
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
    if not math.isfinite(seconds) or seconds > 7 * 24 * 60 * 60:
        return None
    return max(1, math.ceil(seconds))


def _rate_limit_retry_seconds(headers: dict[str, str]) -> int | None:
    retry_after = headers.get("retry-after")
    if retry_after:
        retry_delay = _parse_retry_delay(retry_after)
        if retry_delay is not None:
            return retry_delay
    reset_delays = [
        _parse_retry_delay(headers[name])
        for name in (
            "x-ratelimit-reset-requests",
            "x-ratelimit-reset-tokens",
            "x-ratelimit-reset",
        )
        if headers.get(name)
    ]
    valid_delays = [delay for delay in reset_delays if delay is not None]
    return max(valid_delays) if valid_delays else None


# ── Prompt builder ────────────────────────────────────────────────────────────

def _build_user_prompt(
    code: str,
    language: str,
    project_name: str,
    static_issues: list[dict],
    team_standards: list[dict] | None = None,
    memory_experiences: list[dict] | None = None,
) -> str:

    static_summary = (
        json.dumps(static_issues, indent=2) if static_issues
        else "No static analysis issues detected."
    )

    # Enforcement note so the model cannot ignore static findings
    if static_issues:
        enforcement = (
            f"\n⚠️  MANDATORY: Static analysis found {len(static_issues)} issue(s). "
            "You MUST include ALL of them in your response. "
            "Do NOT claim the code is clean.\n"
        )
    else:
        enforcement = ""

    # Team standards block
    if team_standards:
        lines = [
            f"  {i}. [{s.get('category','general').upper()}] "
            f"{s.get('title','')}: {s.get('description','')}"
            for i, s in enumerate(team_standards, 1)
        ]
        standards_block = (
            "=== TEAM STANDARDS ===\n"
            "Violations must be tagged \"[TEAM STANDARD]\" in the title.\n"
            + "\n".join(lines) + "\n"
        )
    else:
        standards_block = "=== TEAM STANDARDS ===\nNone defined.\n"

    # Memory / Hindsight block
    if memory_experiences:
        mem_lines = []
        for i, exp in enumerate(memory_experiences, 1):
            decision  = exp.get("developer_decision", "pending")
            title     = exp.get("issue_title", "")
            cat       = exp.get("issue_category", "")
            reason    = exp.get("developer_reason", "")
            pref      = exp.get("team_preference", "")
            entry     = f"  {i}. [{cat.upper()}] \"{title}\" — decision: {decision}"
            if reason: entry += f" (reason: {reason})"
            if decision == "accepted" and pref: entry += f" | accepted fix: {pref}"
            mem_lines.append(entry)
        memory_block = (
            "=== TEAM MEMORY (context only — do NOT copy blindly) ===\n"
            + "\n".join(mem_lines) + "\n"
        )
    else:
        memory_block = "=== TEAM MEMORY ===\nNo previous experiences found.\n"

      # Truncate large code without changing source line numbering
    source_code = code[:MAX_CODE_CHARS]

    numbered_source = source_code

    truncation_note = (
        f"\n[Source truncated after {MAX_CODE_CHARS} characters.]"
        if len(code) > MAX_CODE_CHARS
        else ""
    )

    return f"""\
PROJECT: {project_name}
LANGUAGE: {language}

{memory_block}
{standards_block}
=== STATIC ANALYSIS RESULTS ==={enforcement}
{static_summary}

Source lines retain their original order and formatting.
Count lines from 1, including blank lines, when reporting issues.
Do not cite the truncation notice.

=== SOURCE CODE ===
{numbered_source}{truncation_note}

Instructions:
1. Analyse the code independently on its own merits.
2. Check against team standards — label violations "[TEAM STANDARD]".
3. You MUST include ALL static analysis issues listed above.
4. Add any additional issues the static tools may have missed.
Return only the JSON object described in the system prompt.
"""


def _run_gemini_review(
    prompt: str,
    code: str,
    language: str,
    static_issues: list[dict],
    groq_fallback: dict[str, Any],
) -> dict[str, Any]:
    """Try Gemini with bounded response-repair attempts and strict grounding."""
    client = _get_gemini_client()
    if client is None:
        return groq_fallback

    model = os.getenv("GEMINI_REVIEW_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    retry_prompt = prompt

    for attempt in range(1, MAX_RESPONSE_ATTEMPTS + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=retry_prompt,
                config={
                    "system_instruction": _SYSTEM_PROMPT,
                    "max_output_tokens": MAX_TOKENS,
                    "http_options": {"timeout": _gemini_timeout_ms()},
                    "response_mime_type": "application/json",
                    "response_schema": _gemini_response_schema(
                        _AI_REVIEW_RESPONSE_FORMAT["json_schema"]["schema"]
                    ),
                },
            )
            candidates = getattr(response, "candidates", None)
            candidate = candidates[0] if candidates else None
            finish_reason = normalize_finish_reason(
                getattr(candidate, "finish_reason", None)
            )
            usage = getattr(response, "usage_metadata", None)
            completion_tokens = getattr(usage, "candidates_token_count", None)
            if (
                not isinstance(completion_tokens, int)
                or isinstance(completion_tokens, bool)
                or completion_tokens < 0
            ):
                completion_tokens = "unavailable"
            raw = getattr(response, "text", None)
            logger.info(
                "[gemini] response received  model=%s  finish_reason=%s  "
                "max_tokens=%d  completion_tokens=%s  response_chars=%d  attempt=%d",
                model,
                finish_reason,
                MAX_TOKENS,
                completion_tokens,
                len(raw) if isinstance(raw, str) else 0,
                attempt,
            )

            if finish_reason == "MAX_TOKENS":
                raise _InvalidAIResponse("truncated")
            if not isinstance(raw, str) or not raw.strip():
                raise _InvalidAIResponse("empty")

            result = _parse_response(
                raw,
                static_issues,
                code[:MAX_CODE_CHARS],
                language,
                provider="gemini",
            )
            logger.info(
                "[gemini] review complete  issues=%d  overall_risk=%s  attempts=%d",
                len(result.get("issues", [])),
                result.get("overall_risk"),
                attempt,
            )
            return result

        except _InvalidAIResponse as exc:
            logger.warning(
                "[gemini] invalid response  reason=%s  field=%s  detail=%s  attempt=%d",
                exc.reason,
                exc.field or "-",
                exc.detail or "-",
                attempt,
            )
            if exc.detail == "source_parser_unavailable":
                return _fallback(
                    "AI-only findings could not be verified because source parsing is unavailable.",
                    static_issues,
                    "response_source_parser_unavailable",
                )
            if attempt < MAX_RESPONSE_ATTEMPTS:
                if exc.reason == "truncated":
                    guidance = (
                        "The previous response was truncated. Return a shorter, complete JSON "
                        "object. Keep the summary under two sentences and each issue concise. "
                        "Include every required property. If no finding can be grounded, return "
                        "an empty issues array."
                    )
                elif exc.reason == "ungrounded":
                    guidance = _grounding_retry_guidance(exc)
                elif exc.reason == "schema":
                    guidance = _schema_retry_guidance(exc)
                else:
                    guidance = (
                        "The previous response was empty or invalid JSON. Return exactly one "
                        "complete JSON object matching the required schema, with no Markdown "
                        "fences or surrounding prose."
                    )
                retry_prompt = f"{prompt}\n\n{guidance}"
                continue

            return _fallback(
                "Gemini returned an invalid response after bounded retry.",
                static_issues,
                f"gemini_response_{exc.reason}",
            )

        except Exception as exc:  # noqa: BLE001
            diagnostics = gemini_error_diagnostics(
                exc,
                model=model,
                source_code=code,
                prompt=retry_prompt,
            )
            logger.error(
                "[gemini] provider request failed  error_type=%s  model=%s  "
                "http_status=%s  provider_code=%s  provider_error_code=%s  "
                "provider_category=%s  message=%s",
                type(exc).__name__,
                diagnostics["model"],
                diagnostics["http_status"],
                diagnostics["provider_code"],
                diagnostics["provider_error_code"],
                diagnostics["provider_category"],
                diagnostics["message"],
            )
            return _fallback(
                "Gemini provider request failed; static findings were preserved.",
                static_issues,
                f"gemini_{diagnostics['provider_category']}",
            )

    return _fallback(
        "Gemini could not complete a valid review.",
        static_issues,
        "gemini_response_invalid",
    )


# ── Main entry point ──────────────────────────────────────────────────────────

def run_ai_review(
    code: str,
    language: str,
    project_name: str,
    static_issues: list[dict],
    team_standards: list[dict] | None = None,
    memory_experiences: list[dict] | None = None,
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """
    Call the Groq API and return a structured review dict.

    Always returns a safe dict — never raises.
    Returns static findings separately when AI analysis fails.
    """
    logger.info("[groq] review started  language=%s  static_issues=%d  code_chars=%d",
                language, len(static_issues), len(code))
    # Never send literal credential values to the AI provider.
    code = redact_credential_values(code)

    prompt = _build_user_prompt(
        code, language, project_name, static_issues,
        team_standards, memory_experiences,
    )
    try:
        client = _get_client()
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "[groq] client initialization failed  error_type=%s",
            type(exc).__name__,
        )
        return _run_gemini_review(
            prompt,
            code,
            language,
            static_issues,
            _fallback(
                "Groq client could not be initialized.",
                static_issues,
                "client_initialization",
            ),
        )
    if client is None:
        return _run_gemini_review(
            prompt,
            code,
            language,
            static_issues,
            _fallback(
                "GROQ_API_KEY is not configured.",
                static_issues,
                "not_configured",
            ),
        )

    logger.info("[groq] sending request  model=%s  prompt_chars=%d", model, len(prompt))

    try:
        retry_prompt = prompt
        for attempt in range(1, MAX_RESPONSE_ATTEMPTS + 1):
            try:
                response = client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": retry_prompt},
                    ],
                    response_format=_AI_REVIEW_RESPONSE_FORMAT,
                    temperature=TEMPERATURE,
                    max_tokens=MAX_TOKENS,
                )
            except BadRequestError as exc:
                status_code, provider_code, parameter, message = _bad_request_diagnostics(
                    exc,
                    code=code,
                    prompt=prompt,
                )
                if provider_code == "json_validate_failed":
                    if attempt < MAX_RESPONSE_ATTEMPTS:
                        logger.warning(
                            "[groq] response schema rejected  status=%s  "
                            "provider_code=%s  parameter=%s  message=%s  attempt=%d",
                            status_code,
                            provider_code,
                            parameter,
                            message,
                            attempt,
                        )
                        retry_prompt = (
                            f"{prompt}\n\nThe previous response failed schema validation. "
                            f"{_RISK_LEVEL_PROMPT} "
                            "Return one complete JSON object. Include every required property "
                            "on every issue: severity, category, title, explanation, "
                            "recommendation, line, source, confidence, and beginner_explanation. "
                            "The beginner_explanation object must include problem, cause, impact, "
                            "fix, example, and concept as strings; use empty strings when needed. "
                            "Use a positive integer line number. Do not omit properties or use null."
                        )
                        continue
                    logger.error(
                        "[groq] response schema validation failed after retry  "
                        "status=%s  provider_code=%s  parameter=%s  message=%s",
                        status_code,
                        provider_code,
                        parameter,
                        message,
                    )
                    return _fallback(
                        "Groq could not return a response matching the required review schema after retry.",
                        static_issues,
                        "response_schema",
                    )
                raise
            try:
                choice = response.choices[0]
                message = choice.message
            except (IndexError, AttributeError, TypeError) as exc:
                logger.warning(
                    "[groq] invalid response  model=%s  reason=response_structure  "
                    "content_type=%s  attempt=%d",
                    model,
                    type(exc).__name__,
                    attempt,
                )
                if attempt < MAX_RESPONSE_ATTEMPTS:
                    retry_prompt = f"{prompt}\n\nReturn one complete JSON object matching the required schema."
                    continue
                return _fallback(
                    "Groq returned an unexpected response structure.",
                    static_issues,
                    "response_structure",
                )
            response_model = getattr(response, "model", None) or model
            finish_reason = getattr(choice, "finish_reason", None) or "unknown"
            response_content = getattr(message, "content", None)
            content_type = type(response_content).__name__
            raw = response_content if isinstance(response_content, str) else ""
            usage = getattr(response, "usage", None)
            completion_tokens = getattr(usage, "completion_tokens", None)
            if (
                not isinstance(completion_tokens, int)
                or isinstance(completion_tokens, bool)
                or completion_tokens < 0
            ):
                completion_tokens = "unavailable"
            logger.info(
                "[groq] response received  model=%s  response_model=%s  "
                "finish_reason=%s  content_type=%s  chars=%d  completion_tokens=%s  "
                "max_tokens=%d  attempt=%d",
                model,
                response_model,
                finish_reason,
                content_type,
                len(raw),
                completion_tokens,
                MAX_TOKENS,
                attempt,
            )
            try:
                if not isinstance(response_content, str):
                    raise _InvalidAIResponse("content_type")
                if finish_reason == "length":
                    raise _InvalidAIResponse("truncated")
                result = _parse_response(
                    raw,
                    static_issues,
                    code[:MAX_CODE_CHARS],
                    language,
                    provider="groq",
                )
            except _InvalidAIResponse as exc:
                logger.warning(
                    "[groq] invalid response  reason=%s  field=%s  detail=%s  "
                    "finish_reason=%s  chars=%d  attempt=%d",
                    exc.reason,
                    exc.field or "-",
                    exc.detail or "-",
                    finish_reason,
                    len(raw),
                    attempt,
                )
                if exc.detail == "source_parser_unavailable":
                    return _fallback(
                        "AI-only findings could not be verified because source parsing is unavailable.",
                        static_issues,
                        "response_source_parser_unavailable",
                    )
                if attempt < MAX_RESPONSE_ATTEMPTS:
                    retry_guidance = (
                        "The previous response was truncated. Keep the summary under 2 sentences, "
                        "make each issue concise, and include every required property. "
                        "The beginner_explanation object must include all six string properties; "
                        "use empty strings when details are not applicable. If no finding can be "
                        "grounded, return an empty issues array."
                        if exc.reason == "truncated"
                        else _schema_retry_guidance(exc)
                        if exc.reason == "schema"
                        else _grounding_retry_guidance(exc)
                        if exc.reason == "ungrounded"
                        else "Your previous response did not conform to the required JSON schema. "
                        "Return one complete JSON object only. Ensure `overall_risk` and `summary` "
                        "are strings and `issues` is an array of fully valid issue objects."
                    )
                    retry_prompt = f"{prompt}\n\n{retry_guidance}"
                    continue
                if exc.reason == "truncated":
                    logger.warning(
                        "[groq] truncated response after retry; trying Gemini fallback"
                    )
                    return _run_gemini_review(
                        f"{retry_prompt}\n\nReturn a complete, concise review. Preserve the "
                        "blank-line grounding instructions above; include only findings that "
                        "pass source grounding.",
                        code,
                        language,
                        static_issues,
                        _fallback(
                            "Groq returned a truncated response after retry.",
                            static_issues,
                            "response_truncated",
                        ),
                    )
                if exc.reason == "ungrounded":
                    logger.warning(
                        "[groq] grounding validation failed after retry; trying Gemini fallback"
                    )
                    return _run_gemini_review(
                        f"{prompt}\n\n{_grounding_retry_guidance(exc)}",
                        code,
                        language,
                        static_issues,
                        _fallback(
                            "Groq returned an invalid response after retry.",
                            static_issues,
                            "response_ungrounded",
                        ),
                    )
                return _fallback(
                    "Groq returned an empty response." if exc.reason == "empty"
                    else "Groq returned an invalid response after retry.",
                    static_issues,
                    f"response_{exc.reason}",
                )
            logger.info("[groq] review complete  issues=%d  overall_risk=%s  ai_available=%s",
                        len(result.get("issues", [])), result.get("overall_risk"), result.get("ai_available"))
            return result
        return _fallback(
            "Groq returned an invalid response after retry.",
            static_issues,
            "response_invalid",
        )

    except AuthenticationError:
        logger.error("[groq] authentication failed — GROQ_API_KEY is invalid")
        return _run_gemini_review(
            prompt,
            code,
            language,
            static_issues,
            _fallback(
                "Groq authentication failed. Check your GROQ_API_KEY.",
                static_issues,
                "authentication",
            ),
        )
    except RateLimitError as exc:
        status_code, provider_error, quota, headers = _rate_limit_diagnostics(exc)
        retry_seconds = _rate_limit_retry_seconds(headers)
        retry_after_at = (
            (datetime.now(timezone.utc) + timedelta(seconds=retry_seconds)).isoformat()
            if retry_seconds is not None
            else None
        )

        logger.error(
            "[groq] rate limit exceeded  status=%s  provider_error=%s  "
            "quota=%s  headers=%s",
            status_code,
            provider_error,
            quota,
            headers,
        )

        retry_message = (
            f" Retry after approximately {retry_seconds} seconds."
            if retry_seconds is not None
            else " Please try again after the provider's limit resets."
        )

        groq_fallback = _fallback(
            f"Groq rate limit reached.{retry_message}",
            static_issues,
            "rate_limited",
            retry_after_at=retry_after_at,
        )
        fallback_to_gemini = (
            quota in {"RPM", "TPM"}
            or (
                quota == "unspecified"
                and retry_seconds is not None
                and retry_seconds <= 60
            )
        )
        if not fallback_to_gemini:
            logger.warning(
                "[groq] skipping Gemini fallback after rate limit; "
                "preserving static analysis findings."
            )
            return groq_fallback

        logger.warning(
            "[groq] temporary rate limit  quota=%s  trying Gemini fallback",
            quota,
        )
        result = _run_gemini_review(
            prompt,
            code,
            language,
            static_issues,
            groq_fallback,
        )
        if retry_after_at is not None:
            result["retry_after_at"] = retry_after_at
        return result
    except APITimeoutError:
        logger.error("[groq] request timed out")
        return _run_gemini_review(
            prompt,
            code,
            language,
            static_issues,
            _fallback("Groq request timed out. Please try again.", static_issues, "timeout"),
        )
    except BadRequestError as exc:
        status_code, provider_code, parameter, message = _bad_request_diagnostics(
            exc,
            code=code,
            prompt=prompt,
        )
        logger.error(
            "[groq] request rejected  status=%s  error_type=%s  "
            "provider_code=%s  parameter=%s  message=%s",
            status_code,
            type(exc).__name__,
            provider_code,
            parameter,
            message,
        )
        status_label = f"HTTP {status_code}" if status_code else "HTTP 400"
        return _fallback(
            f"Groq rejected the AI review request ({status_label}).",
            static_issues,
            "bad_request",
        )
    except APIError as exc:
        logger.error("[groq] API request failed  error_type=%s", type(exc).__name__)
        return _run_gemini_review(
            prompt,
            code,
            language,
            static_issues,
            _fallback("Groq API request failed.", static_issues, "api_error"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("[groq] unexpected review error  error_type=%s", type(exc).__name__)
        return _fallback(
            "An unexpected error occurred during AI analysis.",
            static_issues,
            "unexpected_error",
        )


# ── Connection test ───────────────────────────────────────────────────────────

def test_groq_connection() -> dict[str, Any]:
    """
    Send a minimal request to Groq to verify the API key and connection.
    Returns a status dict — never raises.
    Does NOT log or return the API key value.
    """
    client = _get_client()
    if client is None:
        return {"status": "error", "message": "GROQ_API_KEY is not set."}

    try:
        response = client.chat.completions.create(
            model=DEFAULT_MODEL,
            messages=[{"role": "user", "content": "Reply with exactly: {\"ok\": true}"}],
            temperature=0,
            max_tokens=20,
        )
        content = response.choices[0].message.content or ""
        logger.info("[groq] connection test succeeded  response_chars=%d", len(content))
        return {
            "status":  "ok",
            "message": "Groq API connection successful.",
            "model":   DEFAULT_MODEL,
        }
    except AuthenticationError:
        return {"status": "error", "message": "Invalid GROQ_API_KEY."}
    except APITimeoutError:
        return {"status": "error", "message": "Groq API timed out."}
    except Exception as exc:  # noqa: BLE001
        logger.error("[groq] connection test failed  error_type=%s", type(exc).__name__)
        return {"status": "error", "message": "Groq API connection failed."}


def test_gemini_connection() -> dict[str, Any]:
    """Verify the configured Gemini key and model with a small structured request."""
    client = _get_gemini_client()
    if client is None:
        return {
            "status": "error",
            "message": "GEMINI_API_KEY is not configured.",
            "failure_category": "not_configured",
        }

    model = os.getenv("GEMINI_REVIEW_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    schema = {
        "type": "object",
        "properties": {"status": {"type": "string", "enum": ["ok"]}},
        "required": ["status"],
    }
    try:
        response = client.models.generate_content(
            model=model,
            contents='Return exactly the JSON object {"status":"ok"}.',
            config={
                "max_output_tokens": 32,
                "http_options": {"timeout": _gemini_timeout_ms()},
                "response_mime_type": "application/json",
                "response_schema": schema,
            },
        )
        payload = _decode_json_object(getattr(response, "text", None) or "")
        if payload.get("status") != "ok":
            return {
                "status": "error",
                "model": model,
                "message": "Gemini returned an unexpected connection-test response.",
                "failure_category": "invalid_test_response",
            }
        return {"status": "ok", "model": model, "message": "Gemini API connection successful."}
    except Exception as exc:  # noqa: BLE001
        diagnostics = gemini_error_diagnostics(
            exc,
            model=model,
            source_code="",
            prompt='Return exactly the JSON object {"status":"ok"}.',
        )
        logger.error(
            "[gemini] connection test failed  error_type=%s  model=%s  "
            "http_status=%s  provider_code=%s  provider_category=%s  message=%s",
            type(exc).__name__,
            diagnostics["model"],
            diagnostics["http_status"],
            diagnostics["provider_code"],
            diagnostics["provider_category"],
            diagnostics["message"],
        )
        return {
            "status": "error",
            "model": model,
            "message": "Gemini API connection failed. Check the configured key, model access, quota, and network.",
            "failure_category": diagnostics["provider_category"],
        }


# ── Response parser ───────────────────────────────────────────────────────────

def _decode_json_object(raw: str) -> dict[str, Any]:
    if not raw.strip():
        raise _InvalidAIResponse("empty")

    decoder = json.JSONDecoder()
    stripped = raw.strip().lstrip("\ufeff")
    candidates = [stripped]

    # Groq may ignore strict JSON mode and return a Markdown code fence or place
    # prose around the object. Extract fence contents and surrounding JSON safely.
    for match in re.finditer(r"```(?:json|JSON)?\s*([\s\S]*?)```", stripped):
        candidates.append(match.group(1).strip())

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data

    # Accept a JSON object surrounded by explanatory text, but never parse fields
    # from that surrounding text as findings.
    for start, char in enumerate(raw):
        if char != "{":
            continue
        try:
            data, _ = decoder.raw_decode(raw, start)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    raise _InvalidAIResponse("json")


def _gemini_response_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Remove JSON Schema keywords unsupported by Gemini's response schema."""
    unsupported_keywords = {"additionalProperties", "additional_properties"}

    def convert(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: convert(nested)
                for key, nested in value.items()
                if key not in unsupported_keywords
            }
        if isinstance(value, list):
            return [convert(item) for item in value]
        return value

    return convert(schema)


def _normalize_enum(
    value: Any,
    field: str,
    allowed: tuple[str, ...],
    aliases: dict[str, str] | None = None,
) -> str:
    if not isinstance(value, str):
        raise _InvalidAIResponse("schema", field, "type")
    normalized = value.strip().lower()
    if not normalized:
        raise _InvalidAIResponse("schema", field, "empty")
    normalized = (aliases or {}).get(normalized, normalized)
    if normalized not in allowed:
        raise _InvalidAIResponse("schema", field, "unsupported_value")
    return normalized


def _required_string(
    record: dict,
    field: str,
    max_length: int,
    aliases: tuple[str, ...] = (),
    field_path: str | None = None,
) -> str:
    if field in record:
        value = record[field]
    else:
        alias = next((name for name in aliases if name in record), None)
        if alias is None:
            raise _InvalidAIResponse("schema", field_path or field, "missing")
        value = record[alias]
    if not isinstance(value, str):
        raise _InvalidAIResponse("schema", field_path or field, "type")
    if not value.strip():
        raise _InvalidAIResponse("schema", field_path or field, "empty")
    return value.strip()[:max_length]


def _validate_response_fields(
    record: dict[str, Any],
    allowed_fields: set[str],
    field_path: str,
) -> None:
    unexpected = record.keys() - allowed_fields
    if unexpected:
        field = sorted(unexpected)[0]
        raise _InvalidAIResponse("schema", f"{field_path}.{field}", "unexpected")


def _schema_retry_guidance(error: _InvalidAIResponse) -> str:
    expected = {
        "overall_risk": "one of critical, high, medium, low, or info",
        "summary": "a non-empty string",
        "issues": "an array",
        "severity": "one of critical, error, warning, or info (high/medium/low are accepted aliases)",
        "category": "one of security, quality, naming, unused, complexity, syntax, or style",
        "line": "a positive integer identifying a source line",
        "source": "one of ast, pylint, bandit, secrets, syntax, tree_sitter, team_standard, static, or ai",
        "confidence": "high, medium, or low",
        "beginner_explanation": (
            "an object with problem, cause, impact, fix, example, and concept string fields"
        ),
        "title": "a non-empty string",
        "explanation": "a non-empty string (or use description)",
        "recommendation": "a non-empty string (or use suggested_fix or fix)",
    }
    field_name = (error.field or "").rsplit(".", 1)[-1]
    requirement = expected.get(field_name, "the required type and value")
    return (
        f"The previous JSON had an invalid field `{error.field or 'unknown'}` "
        f"({error.detail or 'invalid'}). Correct that field: it must be {requirement}. "
        f"{_RISK_LEVEL_PROMPT} "
        "Every issue must include severity, category, title, explanation, recommendation, "
        "line, source, confidence, and beginner_explanation. The beginner_explanation object "
        "must include problem, cause, impact, fix, example, and concept as strings. "
        "Do not include the rejected value; return one complete JSON object."
    )


def _grounding_retry_guidance(error: _InvalidAIResponse) -> str:
    issue_label = str(error.issue_index) if error.issue_index is not None else "unknown"
    line_label = str(error.cited_line) if error.cited_line is not None else "unknown"
    condition = error.detail or "unresolved grounding condition"
    if condition == "no_referenced_identifier_in_finding":
        return (
            "The previous finding did not name an identifier that exists in the source "
            f"(issue index {issue_label}, cited line {line_label}). Include an exact, "
            "backtick-quoted variable, function, class, or property name from the relevant "
            "parsed statement in the title or explanation. If no such identifier directly "
            "supports the finding, omit it. Return one complete JSON object."
        )
    if condition == "cited_line_blank":
        if error.citation_line_candidates:
            candidate_lines = ", ".join(
                str(line) for line in error.citation_line_candidates
            )
            citation_guidance = (
                f"Line {line_label} is blank. Candidate nonblank lines in the same "
                f"parser-bounded statement with a referenced identifier: {candidate_lines}. "
                "Choose one only if it directly supports the finding; otherwise omit the finding. "
                "Do not shift the citation automatically."
            )
        else:
            citation_guidance = (
                f"Line {line_label} is blank, and no safe nonblank citation candidate was found "
                "in the same parser-bounded statement. Cite a different nonblank line only if it "
                "directly supports the finding; otherwise omit the finding. Do not shift the "
                "citation to an adjacent line automatically."
            )
        return (
            "The previous response cited a blank source line "
            f"(issue index {issue_label}, cited line {line_label}). "
            f"{citation_guidance} Line numbers are 1-based and blank lines count. "
            "Keep the summary and issue explanations concise while including all required fields. "
            "If no finding can be directly grounded, return an empty issues array. "
            "Return one complete JSON object."
        )
    return (
        "The previous response included a finding that could not be grounded in the submitted source "
        f"(issue index {issue_label}, cited line {line_label}, condition: {condition}). "
        "Only report issues directly supported by the source or listed static findings. "
        "Every finding must use a valid source line number for a nonblank line directly "
        "involved in the finding. Include an exact identifier from that line in the title or "
        "explanation. For a multi-line statement, cite a line within that same statement and "
        "include an exact identifier from that statement. Match identifier spelling exactly as "
        "it appears in the submitted source. Do not cite an unrelated statement merely because its "
        "identifiers appear elsewhere, and do not invent identifiers or literal values. "
        "Omit unsupported AI-only findings, and return one complete JSON object."
    )


def _parse_response(
    raw: str,
    static_issues: list[dict],
    code: str,
    language: str,
    *,
    provider: str = "ai",
) -> dict[str, Any]:
    """Parse and strictly validate one complete AI review object."""
    data = _decode_json_object(raw)
    _validate_response_fields(
        data,
        {"overall_risk", "summary", "issues"},
        "response",
    )
    risk = data.get("overall_risk")
    summary = data.get("summary")
    raw_issues = data.get("issues")
    risk = _normalize_enum(risk, "overall_risk", RISK_LEVELS)
    if not isinstance(summary, str):
        raise _InvalidAIResponse("schema", "summary", "type")
    if not summary.strip():
        raise _InvalidAIResponse("schema", "summary", "empty")
    if not isinstance(raw_issues, list):
        raise _InvalidAIResponse("schema", "issues", "type")

    issues = []
    for index, item in enumerate(raw_issues):
        item_path = f"issues[{index}]"
        if not isinstance(item, dict):
            raise _InvalidAIResponse("schema", item_path, "type")
        _validate_response_fields(
            item,
            set(_REVIEW_ISSUE_FIELDS)
            | set(_EXPLANATION_ALIASES)
            | set(_RECOMMENDATION_ALIASES),
            item_path,
        )
        severity = _normalize_enum(
            item.get("severity"),
            f"{item_path}.severity",
            ("critical", "error", "warning", "info"),
            _SEVERITY_ALIASES,
        )
        category = _normalize_enum(
            item.get("category"),
            f"{item_path}.category",
            _ALLOWED_CATEGORIES,
            _CATEGORY_ALIASES,
        )
        line = item.get("line")
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            raise _InvalidAIResponse("schema", f"{item_path}.line", "type_or_range")
        source = _normalize_enum(
            item.get("source"),
            f"{item_path}.source",
            _ALLOWED_SOURCES,
        )
        confidence = _normalize_enum(
            item.get("confidence"),
            f"{item_path}.confidence",
            _ALLOWED_CONFIDENCE,
        )
        beginner = item.get("beginner_explanation")
        if not isinstance(beginner, dict):
            raise _InvalidAIResponse(
                "schema",
                f"{item_path}.beginner_explanation",
                "missing" if "beginner_explanation" not in item else "type",
            )
        _validate_response_fields(
            beginner,
            set(_BEGINNER_FIELDS),
            f"{item_path}.beginner_explanation",
        )
        for key in _BEGINNER_FIELDS:
            if key not in beginner:
                raise _InvalidAIResponse(
                    "schema",
                    f"{item_path}.beginner_explanation.{key}",
                    "missing",
                )
            if not isinstance(beginner[key], str):
                raise _InvalidAIResponse(
                    "schema",
                    f"{item_path}.beginner_explanation.{key}",
                    "type",
                )

        issues.append({
            "severity": severity,
            "category": category,
            "title": _required_string(item, "title", 200, field_path=f"{item_path}.title"),
            "explanation": _required_string(
                item,
                "explanation",
                1000,
                aliases=_EXPLANATION_ALIASES,
                field_path=f"{item_path}.explanation",
            ),
            "recommendation": _required_string(
                item,
                "recommendation",
                1000,
                aliases=_RECOMMENDATION_ALIASES,
                field_path=f"{item_path}.recommendation",
            ),
            "line": line,
            "source": source,
            "confidence": confidence,
            "beginner_explanation": {
                key: beginner[key].strip()[:500]
                for key in _BEGINNER_FIELDS
            },
        })

    identifiers_by_line = source_identifiers_by_line(language, code)
    ai_only_issues = [
        (issue_index, issue)
        for issue_index, issue in enumerate(issues)
        if not any(
            findings_equivalent(issue, static_issue)
            for static_issue in static_issues
        )
    ]
    if ai_only_issues and identifiers_by_line is None:
        issue_index, issue = ai_only_issues[0]
        raise _InvalidAIResponse(
            "ungrounded",
            field=f"issues[{issue_index}]",
            detail="source_parser_unavailable",
            issue_index=issue_index,
            cited_line=issue["line"],
        )
    identifiers = (
        {
            identifier
            for line_identifiers in identifiers_by_line.values()
            for identifier in line_identifiers
        }
        if identifiers_by_line is not None
        else None
    )
    if identifiers_by_line is not None and identifiers is not None:
        string_words_by_line = _source_string_words_by_line(language, code)
        for issue_index, issue in ai_only_issues:
            diagnostics = _issue_grounding_diagnostics(
                issue,
                code,
                identifiers,
                identifiers_by_line.get(issue["line"], set()),
                string_words_by_line,
                language=language,
                identifiers_by_line=identifiers_by_line,
            )
            condition = diagnostics["failure_condition"]
            if condition:
                logger.warning(
                    "[%s] grounding rejected  reason=ungrounded  issue_index=%d  "
                    "cited_line=%d  line_exists=%s  references_exist=%s  "
                    "reference_count=%d  line_anchor_exists=%s  condition=%s",
                    provider,
                    issue_index,
                    issue["line"],
                    diagnostics["line_exists"],
                    diagnostics["references_exist"],
                    diagnostics["reference_count"],
                    diagnostics["line_anchor_exists"],
                    condition,
                )
                raise _InvalidAIResponse(
                    "ungrounded",
                    field=f"issues[{issue_index}]",
                    detail=condition,
                    issue_index=issue_index,
                    cited_line=issue["line"],
                    citation_line_candidates=diagnostics["citation_line_candidates"],
                )

    ai_issues = []
    for issue in issues:
        if any(findings_equivalent(issue, static_issue) for static_issue in static_issues):
            continue
        if any(findings_equivalent(issue, previous) for previous in ai_issues):
            continue
        ai_issues.append({**issue, "source": "ai"})

    # ── Enforce correct overall_risk based on actual issue severities ─────
    # The AI sometimes returns "medium" even when all issues are "info".
    # Recalculate from the actual issue list to guarantee accuracy.
    ai_risk = risk
    actual_sevs = [
        str(issue.get("severity", "")).lower()
        for issue in [*static_issues, *ai_issues]
    ]
    if "critical" in actual_sevs:
        computed_risk = "critical"
    elif "error" in actual_sevs:
        computed_risk = "high"
    elif "warning" in actual_sevs:
        computed_risk = "medium"
    elif any(s in ("low", "info") for s in actual_sevs):
        computed_risk = "info"
    else:
        computed_risk = "info"   # no issues at all

    final_risk = computed_risk

    logger.info(
        "[groq] risk correction: ai_said=%s computed=%s final=%s ai_issues=%d static_issues=%d",
        ai_risk,
        computed_risk,
        final_risk,
        len(ai_issues),
        len(static_issues),
    )

    return {
        "overall_risk": final_risk,
        "summary":      summary.strip()[:2000],
        "issues":       ai_issues,
        "static_issues": static_issues,
        "ai_available": True,
        "fallback_reason": None,
        "failure_category": None,
    }


def _source_string_words_by_line(language: str, code: str) -> dict[int, set[str]]:
    tree = _parse_source(language, code)
    if tree is None:
        return {}

    words_by_line: dict[int, set[str]] = {}
    nodes = [tree.root_node]
    while nodes:
        node = nodes.pop()
        if node.type in _STRING_CONTENT_NODE_TYPES:
            literal_parts = [(node.start_point.row + 1, node.text.decode("utf-8", errors="ignore"))]
        elif node.type in _STRING_LITERAL_NODE_TYPES:
            descendants = [child for child in _walk_nodes(node) if child != node]
            content_nodes = [
                child for child in descendants
                if child.type in _STRING_CONTENT_NODE_TYPES
            ]
            literal_parts = (
                []
                if content_nodes
                else [(node.start_point.row + 1, node.text.decode("utf-8", errors="ignore"))]
            )
        else:
            literal_parts = []

        for start_line, text in literal_parts:
            for offset, line_text in enumerate(text.splitlines() or [text]):
                line_words = {
                    word
                    for word in _STRING_REFERENCE_PATTERN.findall(line_text)
                    if word.lower() not in _NON_SYMBOL_REFERENCES
                }
                if line_words:
                    words_by_line.setdefault(start_line + offset, set()).update(line_words)
        nodes.extend(node.children)
    return words_by_line


def _walk_nodes(node: Any):
    yield node
    for child in node.children:
        yield from _walk_nodes(child)


def _issue_grounding_diagnostics(
    issue: dict[str, Any],
    code: str,
    identifiers: set[str],
    line_identifiers: set[str],
    string_words_by_line: dict[int, set[str]] | None = None,
    *,
    language: str | None = None,
    identifiers_by_line: dict[int, set[str]] | None = None,
) -> dict[str, Any]:
    lines = code.splitlines()
    line = issue["line"]
    line_exists = 1 <= line <= len(lines)
    line_has_code = line_exists and bool(lines[line - 1].strip())
    identifier_pattern = re.compile(r"`([A-Za-z_$][A-Za-z0-9_$]*)\s*(?:\(\s*\))?`")
    call_pattern = re.compile(r"(?<![\w$])([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
    styled_identifier_pattern = re.compile(
        r"(?<![\w$])([A-Za-z_$][A-Za-z0-9_$]*_[A-Za-z0-9_$]+|"
        r"[a-z][A-Z][A-Za-z0-9_$]*)(?![\w$])"
    )
    explicit_references: set[str] = set()
    call_references: set[str] = set()
    styled_references: set[str] = set()
    for field in ("title", "explanation"):
        explicit_references.update(identifier_pattern.findall(issue[field]))
        call_references.update(call_pattern.findall(issue[field]))
        styled_references.update(styled_identifier_pattern.findall(issue[field]))

    references = {
        reference for reference in (
            explicit_references | call_references | styled_references
        )
        if (
            reference.lower() not in _NON_SYMBOL_REFERENCES
            or reference in identifiers
        )
    }
    string_words_by_line = string_words_by_line or {}
    all_string_words = {
        word for line_words in string_words_by_line.values() for word in line_words
    }
    literal_references = explicit_references - call_references
    missing_references = {
        reference for reference in references
        if reference not in identifiers
        and not (
            reference in literal_references
            and reference in all_string_words
        )
    }
    has_source_identifier = bool(references.intersection(identifiers))
    line_anchor_exists = bool(references.intersection(line_identifiers))
    citation_line_candidates: list[int] = []
    if (
        line_exists
        and not line_has_code
        and references
        and not missing_references
        and language is not None
        and identifiers_by_line is not None
    ):
        statement_region = extract_statement_region(
            language,
            code,
            line,
            exclude_definitions=True,
        )
        if statement_region is not None:
            statement_start_line, statement_end_line = statement_region[2:]
            for candidate_line in range(statement_start_line, statement_end_line + 1):
                if (
                    candidate_line == line
                    or not 1 <= candidate_line <= len(lines)
                    or not lines[candidate_line - 1].strip()
                ):
                    continue
                candidate_anchor = (
                    bool(
                        references.intersection(
                            identifiers_by_line.get(candidate_line, set())
                        )
                    )
                )
                if candidate_anchor:
                    citation_line_candidates.append(candidate_line)
    if (
        not line_anchor_exists
        and line_exists
        and line_has_code
        and not missing_references
        and language is not None
        and identifiers_by_line is not None
    ):
        statement_region = extract_statement_region(language, code, line)
        if statement_region is not None:
            statement_start_line, statement_end_line = statement_region[2:]
            statement_identifiers = {
                identifier
                for source_line in range(statement_start_line, statement_end_line + 1)
                for identifier in identifiers_by_line.get(source_line, set())
            }
            line_anchor_exists = bool(references.intersection(statement_identifiers))

    if not line_exists:
        failure_condition = "cited_line_out_of_range"
    elif not line_has_code:
        failure_condition = "cited_line_blank"
    elif not references:
        failure_condition = "no_referenced_identifier_in_finding"
    elif missing_references:
        failure_condition = "referenced_identifier_not_in_source"
    elif not has_source_identifier:
        failure_condition = "no_referenced_identifier_in_finding"
    elif not line_anchor_exists:
        failure_condition = "no_referenced_identifier_on_cited_line"
    else:
        failure_condition = None

    return {
        "line_exists": line_exists,
        "references_exist": not missing_references and has_source_identifier,
        "reference_count": len(references),
        "line_anchor_exists": line_anchor_exists,
        "failure_condition": failure_condition,
        "citation_line_candidates": tuple(citation_line_candidates),
    }


def _issue_references_source(
    issue: dict[str, Any],
    code: str,
    identifiers: set[str],
    line_identifiers: set[str],
    string_words_by_line: dict[int, set[str]] | None = None,
) -> bool:
    return _issue_grounding_diagnostics(
        issue,
        code,
        identifiers,
        line_identifiers,
        string_words_by_line,
    )["failure_condition"] is None


def _static_risk(static_issues: list[dict]) -> str | None:
    severities = {str(issue.get("severity") or "").lower() for issue in static_issues}
    if "critical" in severities:
        return "critical"
    if severities.intersection({"error", "high"}):
        return "high"
    if severities.intersection({"warning", "medium"}):
        return "medium"
    if severities:
        return "info"
    return None


def _fallback(
    reason: str,
    static_issues: list[dict],
    failure_category: str = "unavailable",
    retry_after_at: str | None = None,
) -> dict[str, Any]:
    """
    Graceful degraded review with static findings kept out of the AI issue list.
    """
    risk = _static_risk(static_issues)

    summary = (
        f"AI review unavailable — {reason} "
        f"Showing {len(static_issues)} static analysis result(s). Highest severity: {risk}."
        if static_issues else
        f"AI review unavailable — {reason} Static analysis found no issues."
    )

    return {
        "overall_risk":    risk,
        "summary":         summary,
        "issues":          [],
        "static_issues":   static_issues,
        "ai_available":    False,
        "fallback_reason": reason,
        "failure_category": failure_category,
        "retry_after_at": retry_after_at,
    }
