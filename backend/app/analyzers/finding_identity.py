"""Stable, location-aware finding identity and cross-source matching."""

from __future__ import annotations

import posixpath
import re
from typing import Any


_NON_DISTINCTIVE_TITLE_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could",
    "error", "for", "from", "in", "is", "it", "may", "might", "of",
    "on", "or", "possible", "potential", "risk", "the", "this", "to",
    "when", "where", "with",
}
_ISSUE_KIND_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
         (
        "dynamic_code_execution",
        re.compile(
            r"\b(?:eval|exec)\b"
            r"|\b(?:dynamic|arbitrary)\s+code\s+execution\b"
        ),
    ),
        (
        "hardcoded_credential",
        re.compile(
            r"\b(?:hardcoded|hard-coded)\s+"
            r"(?:password|credential|secret|token|api key)\b"
            r"|\b(?:password|credential|secret|token|api key)"
            r"\s+(?:hardcoded|hard-coded)\b"
        ),
    ),
    (
        "division_by_zero",
        re.compile(
            r"\b(?:division|divide|dividing|divisor|modulo|remainder)\b"
            r".{0,80}\b(?:zero|empty)\b"
            r"|\b(?:zero|empty)\b.{0,80}"
            r"\b(?:division|divide|dividing|divisor|modulo|remainder)\b",
        ),
    ),
    (
        "out_of_bounds",
        re.compile(r"\b(?:out of bounds|out-of-bounds|out of range|out-of-range)\b"),
    ),
    (
        "null_dereference",
        re.compile(
            r"\bnull(?:ptr| pointer| reference)?\b.{0,50}"
            r"\b(?:dereference|access|call|member)\b"
            r"|\b(?:dereference|access|call|member)\b.{0,50}\bnull\b",
        ),
    ),
    (
        "uninitialized_read",
        re.compile(r"\b(?:uninitialized|uninitialised)\b.{0,50}\b(?:read|use|variable|value)\b"),
    ),
    (
        "missing_return",
        re.compile(r"\bmissing return\b|\breturn(?:s|ing)? no value\b"),
    ),
    (
        "memory_leak",
        re.compile(r"\bmemory leak\b|\bleaked allocation\b"),
    ),
)
_SUBJECT_STOP_WORDS = _NON_DISTINCTIVE_TITLE_WORDS | {
    "access", "array", "bounds", "call", "container", "dereference",
    "divide", "division", "empty", "index", "member", "null", "out",
    "pointer", "range", "reference", "remainder", "size", "zero",
}
_SUBJECT_FIELDS = (
    "expression", "affected_expression", "symbol", "identifier", "variable",
    "operand",
)
FindingIdentity = tuple[str, str, str, int, int, int, int, str]


def _value(issue: Any, name: str, *aliases: str) -> Any:
    for key in (name, *aliases):
        if isinstance(issue, dict):
            candidate = issue.get(key)
        else:
            candidate = getattr(issue, key, None)
        if candidate is not None:
            return candidate
    return None


def _positive_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        normalized = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return normalized if normalized > 0 else 0


def _normalized_title(value: Any) -> str:
    title = re.sub(r"^\[[^\]]+\]\s*", "", str(value or ""))
    return " ".join(re.findall(r"[a-z0-9]+", title.lower()))


def _normalized_detail(issue: Any) -> str:
    description = _value(issue, "description", "explanation")
    recommendation = _value(issue, "recommendation", "recommended_solution")
    return " ".join(
        re.findall(
            r"[a-z0-9]+",
            f"{description or ''} {recommendation or ''}".lower(),
        )
    )


def _normalized_path(value: Any) -> str:
    path = str(value or "").strip().replace("\\", "/")
    if not path:
        return ""
    normalized = posixpath.normpath(path)
    return "" if normalized == "." else normalized


def _category(issue: Any) -> str:
    value = _value(issue, "category")
    return str(getattr(value, "value", value) or "").strip().lower()


def _rule_id(issue: Any) -> str:
    value = _value(issue, "rule_id", "standard_id", "rule")
    return str(value or "").strip().lower()


def _issue_kind(issue: Any) -> str:
    title = _normalized_title(_value(issue, "title"))
    for kind, pattern in _ISSUE_KIND_PATTERNS:
        if pattern.search(title):
            return kind

    details = _normalized_detail(issue)
    for kind, pattern in _ISSUE_KIND_PATTERNS:
        if pattern.search(details):
            return kind
    return ""


def _subject_evidence(issue: Any) -> set[str]:
    subjects: set[str] = set()
    for field in _SUBJECT_FIELDS:
        value = _value(issue, field)
        if value is not None:
            subjects.update(
                token.lower()
                for token in re.findall(r"[A-Za-z_]\w*", str(value))
                if token.lower() not in _SUBJECT_STOP_WORDS
            )

    text = " ".join(
        str(_value(issue, field) or "")
        for field in ("title", "description", "explanation", "recommendation")
    )
    quoted_values = re.findall(r"`([^`]+)`|['\"]([^'\"]+)['\"]", text)
    for backtick_value, quote_value in quoted_values:
        quoted = backtick_value or quote_value
        subjects.update(
            token.lower()
            for token in re.findall(r"[A-Za-z_]\w*", quoted)
            if token.lower() not in _SUBJECT_STOP_WORDS
        )
    return subjects


def _subjects_compatible(left: Any, right: Any) -> bool:
    left_subjects = _subject_evidence(left)
    right_subjects = _subject_evidence(right)
    return not left_subjects or not right_subjects or bool(left_subjects & right_subjects)


def finding_identity(
    issue: Any,
    *,
    file_path: str | None = None,
) -> FindingIdentity | None:
    """Return exact identity without using analyzer source as a uniqueness key."""
    title = _normalized_title(_value(issue, "title"))
    rule_id = _rule_id(issue)
    if not title and not rule_id:
        return None

    line = _positive_int(_value(issue, "line", "line_number", "start_line"))
    column = _positive_int(_value(issue, "column", "start_column"))
    end_line = _positive_int(_value(issue, "end_line"))
    end_column = _positive_int(_value(issue, "end_column"))
    if not any((line, column, end_line, end_column)):
        return None
    detail = ""
    if not any((column, end_line, end_column)):
        detail = _normalized_detail(issue)
        if not detail:
            return None

    path = _normalized_path(
        file_path
        or _value(issue, "file_path", "path", "filename")
    )
    location_key = f"rule:{rule_id}" if rule_id else f"title:{title}"
    return (
        path,
        _category(issue),
        location_key,
        line,
        column,
        end_line,
        end_column,
        detail,
    )


def findings_equivalent(left: Any, right: Any) -> bool:
    """Match cross-source findings using issue kind and compatible location evidence."""
    left_title = _normalized_title(_value(left, "title"))
    right_title = _normalized_title(_value(right, "title"))
    left_line = _positive_int(_value(left, "line", "line_number", "start_line"))
    right_line = _positive_int(_value(right, "line", "line_number", "start_line"))
    if not left_title or not right_title or not left_line or left_line != right_line:
        return False

    left_path = _normalized_path(_value(left, "file_path", "path", "filename"))
    right_path = _normalized_path(_value(right, "file_path", "path", "filename"))
    left_category = _category(left)
    right_category = _category(right)
    left_column = _positive_int(_value(left, "column", "start_column"))
    right_column = _positive_int(_value(right, "column", "start_column"))
    left_end_line = _positive_int(_value(left, "end_line"))
    right_end_line = _positive_int(_value(right, "end_line"))
    left_end_column = _positive_int(_value(left, "end_column"))
    right_end_column = _positive_int(_value(right, "end_column"))
    if left_path and right_path and left_path != right_path:
        return False
    if left_column and right_column and left_column != right_column:
        return False
    if left_end_line and right_end_line and left_end_line != right_end_line:
        return False
    if left_end_column and right_end_column and left_end_column != right_end_column:
        return False
    if left_category and right_category:
        category_aliases = {"bug": "quality", "correctness": "quality"}
        categories_match = (
            category_aliases.get(left_category, left_category)
            == category_aliases.get(right_category, right_category)
        )
        if not categories_match or (
            left_category != right_category and left_title == right_title
        ):
            return False

    left_rule = _rule_id(left)
    right_rule = _rule_id(right)
    if left_rule and right_rule:
        return left_rule == right_rule and _subjects_compatible(left, right)

    left_kind = _issue_kind(left)
    right_kind = _issue_kind(right)
    if left_kind or right_kind:
        return (
            bool(left_kind)
            and left_kind == right_kind
            and _subjects_compatible(left, right)
        )

    return left_title == right_title and _subjects_compatible(left, right)
