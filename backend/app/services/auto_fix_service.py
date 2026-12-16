"""
Auto-fix service — powered by Groq with Gemini as a backup provider.

Handles two cases:
  CORRECTION:  source_language == target_language  → fix issues, keep same language
  CONVERSION:  source_language != target_language  → convert code to target language AND fix issues

SAFETY: Code is NEVER executed.
"""

from __future__ import annotations

import ast
from bisect import bisect_right
from collections import Counter
from difflib import SequenceMatcher
import hashlib
import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from groq import (
    Groq,
    AuthenticationError,
    RateLimitError,
    APIError,
    APIStatusError,
    APITimeoutError,
    APIResponseValidationError,
)
from google import genai
from app.analyzers.language_analyzer import extract_statement_region, source_parser_status
from app.services.gemini_diagnostics import (
    gemini_error_diagnostics,
    normalize_finish_reason,
)
from app.services.team_standard_analyzer import redact_credential_values

logger = logging.getLogger(__name__)

DEFAULT_FIX_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_AUTOFIX_MODEL = "gemini-3.5-flash-lite"
MAX_CODE_CHARS    = 14_000
DEFAULT_FIX_CONTEXT_CHARS = 14_000
GROQ_CONTEXT_WINDOW_TOKENS = 131_072
MAX_FIX_COMPLETION_TOKENS = 4_096
FIX_CONTEXT_SAFETY_MARGIN_TOKENS = 8_192
_SOURCE_GAP_RETRY_INSTRUCTIONS = (
    "The previous proposal failed immutable source-gap validation. Retry from the original "
    "source with the smallest possible edits needed to address only the selected findings. "
    "Change code only inside the parser-validated editable regions already listed. Preserve "
    "the immutable prefix before the first region, every immutable separator between regions, "
    "and the immutable suffix after the last region exactly, including blank lines and "
    "separators. Return "
    "the complete source file. Do not add variables, imports, helper functions, or unrelated "
    "refactoring."
)
_OUTPUT_TRUNCATION_RETRY_INSTRUCTIONS = (
    "The previous provider response reached its output limit. Retry from the original source "
    "and return one complete JSON object with the complete corrected_code. Keep the summary "
    "and change descriptions concise; never omit source text to fit the response."
)


class _AutoFixResponseTruncated(Exception):
    def __init__(self, provider: str) -> None:
        self.provider = provider


def _fix_context_limit() -> int:
    value = os.getenv("AUTOFIX_MAX_CONTEXT_CHARS", str(DEFAULT_FIX_CONTEXT_CHARS))
    try:
        limit = int(value)
    except ValueError as exc:
        raise RuntimeError("AUTOFIX_MAX_CONTEXT_CHARS must be a positive integer.") from exc
    if limit < 1_000 or limit > MAX_CODE_CHARS:
        raise RuntimeError(
            f"AUTOFIX_MAX_CONTEXT_CHARS must be between 1000 and {MAX_CODE_CHARS}."
        )
    return limit


def _line_offsets(code: str) -> list[int]:
    offsets = [0]
    for line in code.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _line_content_and_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith(("\r", "\n")):
        return line[:-1], line[-1]
    return line, ""


def _preferred_line_ending(
    original_lines: list[str],
    index: int,
    fallback: str,
) -> str:
    for candidate in (index - 1, index):
        if 0 <= candidate < len(original_lines):
            ending = _line_content_and_ending(original_lines[candidate])[1]
            if ending:
                return ending
    for line in original_lines:
        ending = _line_content_and_ending(line)[1]
        if ending:
            return ending
    return fallback or "\n"


def _preserve_source_formatting(original: str, proposed: str) -> str:
    """Keep unchanged source lines and the original newline convention verbatim."""
    if original == proposed:
        return original

    original_lines = original.splitlines(keepends=True)
    proposed_lines = proposed.splitlines(keepends=True)
    if not proposed_lines:
        return proposed

    original_content = [_line_content_and_ending(line)[0] for line in original_lines]
    proposed_content = [_line_content_and_ending(line)[0] for line in proposed_lines]
    matcher = SequenceMatcher(
        a=original_content,
        b=proposed_content,
        autojunk=False,
    )
    proposed_default_ending = next(
        (
            ending
            for ending in (
                _line_content_and_ending(line)[1]
                for line in proposed_lines
            )
            if ending
        ),
        "\n",
    )
    formatted_lines: list[list[str]] = []
    for tag, original_start, original_end, proposed_start, proposed_end in matcher.get_opcodes():
        if tag == "equal":
            formatted_lines.extend(
                [
                    list(_line_content_and_ending(line))
                    for line in original_lines[original_start:original_end]
                ]
            )
            continue

        for offset, line in enumerate(proposed_lines[proposed_start:proposed_end]):
            content, supplied_ending = _line_content_and_ending(line)
            source_index = original_start + offset
            ending = (
                _line_content_and_ending(original_lines[source_index])[1]
                if source_index < original_end
                else ""
            )
            if not ending:
                ending = _preferred_line_ending(
                    original_lines,
                    source_index,
                    supplied_ending or proposed_default_ending,
                )
            formatted_lines.append([content, ending])

    for index, (_, ending) in enumerate(formatted_lines[:-1]):
        if not ending:
            formatted_lines[index][1] = _preferred_line_ending(
                original_lines,
                index,
                proposed_default_ending,
            )

    if formatted_lines:
        original_final_ending = (
            _line_content_and_ending(original_lines[-1])[1]
            if original_lines
            else ""
        )
        if original_final_ending:
            if not formatted_lines[-1][1]:
                formatted_lines[-1][1] = original_final_ending
        else:
            formatted_lines[-1][1] = ""

    return "".join(content + ending for content, ending in formatted_lines)


def calculate_change_hunks(original: str, proposed: str) -> list[dict[str, Any]]:
    """Describe contiguous line changes from the exact original/proposed text."""
    original_lines = original.splitlines(keepends=True)
    proposed_lines = proposed.splitlines(keepends=True)
    matcher = SequenceMatcher(a=original_lines, b=proposed_lines, autojunk=False)
    changes = []
    for tag, original_start, original_end, proposed_start, proposed_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        changes.append({
            "line": original_start + 1,
            "original": "\n".join(
                _line_content_and_ending(line)[0]
                for line in original_lines[original_start:original_end]
            ),
            "fixed": "\n".join(
                _line_content_and_ending(line)[0]
                for line in proposed_lines[proposed_start:proposed_end]
            ),
            "reason": "Derived from the exact source diff.",
        })
    return changes


def _node_span(node: ast.AST, offsets: list[int]) -> tuple[int, int, int, int]:
    start_line = int(getattr(node, "lineno", 0))
    end_line = int(getattr(node, "end_lineno", start_line))
    return offsets[start_line - 1], offsets[end_line], start_line, end_line


def _format_context(lines: list[str], start_line: int, end_line: int) -> str:
    return "\n".join(
        f"L{number}: {lines[number - 1].rstrip()}"
        for number in range(start_line, end_line + 1)
    )


def _coerce_line_number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        return int(value)
    return None


def _python_ast_finding_region(
    original: str,
    line: int,
    column: int | None,
) -> tuple[int, int, int, int] | None:
    try:
        tree = ast.parse(original)
    except (SyntaxError, ValueError, TypeError):
        return None

    offsets = _line_offsets(original)
    candidates = []
    column_candidates = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        start_line = getattr(node, "lineno", 0)
        end_line = getattr(node, "end_lineno", start_line)
        if not start_line <= line <= end_line:
            continue
        start_column = getattr(node, "col_offset", 0)
        end_column = getattr(node, "end_col_offset", start_column)
        span = (
            offsets[start_line - 1],
            offsets[end_line],
            start_line,
            end_line,
        )
        candidates.append(span)
        if (
            column is not None
            and start_line == line
            and start_column <= column <= end_column
        ):
            column_candidates.append(span)

    if not candidates:
        return None
    if column_candidates:
        candidates = column_candidates
    return min(candidates, key=lambda span: (span[1] - span[0], span[2], span[0]))


def _parser_finding_region(
    original: str,
    language: str,
    issue: dict[str, Any],
) -> tuple[int, int] | None:
    if not isinstance(issue, dict):
        return None
    start_line = _coerce_line_number(issue.get("line", issue.get("line_number")))
    if start_line is None:
        return None
    end_line_value = issue.get("end_line", start_line)
    end_line = start_line if end_line_value is None else _coerce_line_number(end_line_value)
    if end_line is None:
        return None
    if (
        start_line < 1
        or end_line < start_line
        or end_line > len(original.splitlines())
    ):
        return None

    column = _coerce_line_number(issue.get("column"))
    if column is not None and column <= 0:
        column = None

    start_region = extract_statement_region(
        language,
        original,
        start_line,
        target_column=column,
    )
    if start_region is None and language.strip().lower() in {"python", "py"}:
        start_region = _python_ast_finding_region(original, start_line, column)
    if start_region is None:
        return None
    end_region = start_region
    if end_line != start_line:
        end_region = extract_statement_region(language, original, end_line)
        if end_region is None and language.strip().lower() in {"python", "py"}:
            end_region = _python_ast_finding_region(original, end_line, None)
    if end_region is None:
        return None
    return min(start_region[2], end_region[2]), max(start_region[3], end_region[3])


def _safe_finding_identifier(issue: Any, index: int) -> str:
    if not isinstance(issue, dict):
        return f"index:{index}"
    value = issue.get("finding_id", issue.get("id", issue.get("rule_id")))
    if value is None:
        return f"index:{index}"
    raw = str(value)
    if re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", raw):
        return raw
    return "sha256:" + hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _line_changes_confined_to_regions(
    original: str,
    proposed: str,
    allowed_regions: list[tuple[int, int]],
    *,
    allow_all_region_start_insertions: bool = False,
) -> bool:
    """Prove every minimum-cost line alignment confines edits to finding regions."""
    original_lines = original.splitlines(keepends=True)
    proposed_lines = proposed.splitlines(keepends=True)
    permitted_lines: list[tuple[int, int]] = []
    for first_line, last_line in sorted(allowed_regions):
        if permitted_lines and first_line <= permitted_lines[-1][1] + 1:
            permitted_lines[-1] = (
                permitted_lines[-1][0],
                max(last_line, permitted_lines[-1][1]),
            )
        else:
            permitted_lines.append((first_line, last_line))

    original_count = len(original_lines)
    proposed_count = len(proposed_lines)
    if not permitted_lines or (original_count + 1) * (proposed_count + 1) > 2_000_000:
        return False

    def line_is_permitted(index: int) -> bool:
        return any(
            first_line - 1 <= index < last_line
            for first_line, last_line in permitted_lines
        )

    def insertion_is_permitted(cursor: int) -> bool:
        return (
            allow_all_region_start_insertions
            and any(cursor == first_line - 1 for first_line, _ in permitted_lines)
            or any(
                first_line <= cursor <= last_line
                for first_line, last_line in permitted_lines
            )
        )

    # Keep immutable original lines as exact anchors. Among alignments that
    # preserve them, reject if an equally cheap alignment places an insertion
    # outside every permitted region.
    infinity = original_count + proposed_count + 1
    safe_previous = [infinity] * (proposed_count + 1)
    unsafe_previous = [infinity] * (proposed_count + 1)
    safe_previous[0] = 0
    for proposed_index in range(1, proposed_count + 1):
        if insertion_is_permitted(0):
            safe_previous[proposed_index] = proposed_index
        else:
            unsafe_previous[proposed_index] = proposed_index

    for original_index in range(1, original_count + 1):
        safe_current = [infinity] * (proposed_count + 1)
        unsafe_current = [infinity] * (proposed_count + 1)

        line_permitted = line_is_permitted(original_index - 1)
        if line_permitted:
            if safe_previous[0] < infinity:
                safe_current[0] = safe_previous[0] + 1
            if unsafe_previous[0] < infinity:
                unsafe_current[0] = unsafe_previous[0] + 1
        else:
            safe_current[0] = infinity
            unsafe_current[0] = infinity

        for proposed_index in range(1, proposed_count + 1):
            safe_cost = infinity
            unsafe_cost = infinity

            diagonal_equal = (
                original_lines[original_index - 1]
                == proposed_lines[proposed_index - 1]
            )
            if line_permitted or diagonal_equal:
                diagonal_cost = 0 if diagonal_equal else 1
                if safe_previous[proposed_index - 1] < infinity:
                    safe_cost = safe_previous[proposed_index - 1] + diagonal_cost
                if unsafe_previous[proposed_index - 1] < infinity:
                    unsafe_cost = unsafe_previous[proposed_index - 1] + diagonal_cost

            if line_permitted:
                if safe_previous[proposed_index] < infinity:
                    safe_cost = min(safe_cost, safe_previous[proposed_index] + 1)
                if unsafe_previous[proposed_index] < infinity:
                    unsafe_cost = min(
                        unsafe_cost,
                        unsafe_previous[proposed_index] + 1,
                    )

            insertion_permitted = insertion_is_permitted(original_index)
            if insertion_permitted:
                if safe_current[proposed_index - 1] < infinity:
                    safe_cost = min(safe_cost, safe_current[proposed_index - 1] + 1)
                if unsafe_current[proposed_index - 1] < infinity:
                    unsafe_cost = min(
                        unsafe_cost,
                        unsafe_current[proposed_index - 1] + 1,
                    )
            else:
                if safe_current[proposed_index - 1] < infinity:
                    unsafe_cost = min(
                        unsafe_cost,
                        safe_current[proposed_index - 1] + 1,
                    )
                if unsafe_current[proposed_index - 1] < infinity:
                    unsafe_cost = min(
                        unsafe_cost,
                        unsafe_current[proposed_index - 1] + 1,
                    )

            safe_current[proposed_index] = safe_cost
            unsafe_current[proposed_index] = unsafe_cost

        safe_previous = safe_current
        unsafe_previous = unsafe_current

    return safe_previous[proposed_count] < unsafe_previous[proposed_count]


def _changes_confined_to_findings(
    original: str,
    proposed: str,
    language: str,
    issues: list[dict[str, Any]],
    *,
    diagnostics: dict[str, Any] | None = None,
) -> bool:
    """Require whole-file fixes to preserve source lines outside located findings."""
    allowed_regions = []
    finding_locations = []

    normalized_line_counts = {"original": None, "proposed": None}
    source_fingerprint = hashlib.sha256(original.encode("utf-8")).hexdigest()[:12]

    def reject(reason: str, changed_ranges: list[dict[str, Any]] | None = None) -> bool:
        if diagnostics is not None:
            diagnostics.update(accepted=False, reason=reason)
        logger.warning(
            "[auto_fix] region validation rejected validator=preserved-gaps-v5 "
            "source_fingerprint=%s "
            "reason=%s findings=%s permitted_region_count=%d permitted_regions=%s "
            "normalized_line_counts=%s changed_line_ranges=%s",
            source_fingerprint,
            reason,
            finding_locations,
            len(allowed_regions),
            allowed_regions,
            normalized_line_counts,
            changed_ranges or [],
        )
        return False

    for index, issue in enumerate(issues):
        if not isinstance(issue, dict):
            finding_locations.append({"index": index, "id": f"index:{index}", "line": None})
            return reject("finding_not_object")
        try:
            line = int(issue.get("line", issue.get("line_number", 0)) or 0)
        except (TypeError, ValueError):
            line = 0
        location = {
            "index": index,
            "id": _safe_finding_identifier(issue, index),
            "line": line,
            "end_line": (
                issue.get("end_line")
                if isinstance(issue.get("end_line"), int)
                and not isinstance(issue.get("end_line"), bool)
                else None
            ),
            "column": issue.get("column") if isinstance(issue.get("column"), int) else None,
        }
        finding_locations.append(location)
        if line < 1:
            return reject("finding_location_missing_or_invalid")
        region = _parser_finding_region(original, language, issue)
        if region is None:
            return reject("parser_region_unavailable_or_finding_span_invalid")
        allowed_regions.append(region)
    if not allowed_regions:
        return reject("no_permitted_regions")

    # Groq commonly normalizes Windows CRLF input to LF. Treat line-ending style
    # and one terminal newline as transport formatting, while retaining all
    # source text within the region comparison.
    original_lines = original.replace("\r\n", "\n").replace("\r", "\n").splitlines(keepends=True)
    proposed_lines = proposed.replace("\r\n", "\n").replace("\r", "\n").splitlines(keepends=True)
    normalized_line_counts = {"original": len(original_lines), "proposed": len(proposed_lines)}
    original_text = "".join(original_lines)
    proposed_text = "".join(proposed_lines)

    # A final line terminator is optional in source files. Ignore exactly that
    # one byte/character difference, but preserve all preceding blank lines.
    if original_text.endswith("\n"):
        original_text = original_text[:-1]
    if proposed_text.endswith("\n"):
        proposed_text = proposed_text[:-1]

    def line_offsets(text: str) -> list[int]:
        offsets = [0]
        for line in text.splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))
        return offsets

    offsets = line_offsets(original_text)
    # Join overlapping or adjacent finding regions before locating immutable gaps.
    permitted_spans = []
    for first_line, last_line in sorted(allowed_regions):
        start = offsets[first_line - 1]
        end = offsets[min(last_line, len(offsets) - 1)]
        if permitted_spans and start <= permitted_spans[-1][1]:
            permitted_spans[-1] = (
                permitted_spans[-1][0],
                max(end, permitted_spans[-1][1]),
            )
        else:
            permitted_spans.append((start, end))

    # Validate preserved source gaps rather than assigning a whole diff opcode
    # to one side of a finding boundary. Repeated/ambiguous anchors fail closed.
    immutable_gaps = []
    cursor = 0
    for start, end in permitted_spans:
        immutable_gaps.append(original_text[cursor:start])
        cursor = end
    immutable_gaps.append(original_text[cursor:])

    rejection_reason = None
    alignment_is_unique = False
    if immutable_gaps[0] and not proposed_text.startswith(immutable_gaps[0]):
        rejection_reason = "immutable_prefix_changed"
    elif immutable_gaps[-1] and not proposed_text.endswith(immutable_gaps[-1]):
        rejection_reason = "immutable_suffix_changed_or_truncated"
    else:
        search_limit = len(proposed_text) - len(immutable_gaps[-1])
        anchor_positions: list[list[int]] = []
        for gap in immutable_gaps[1:-1]:
            positions = []
            position = proposed_text.find(gap, len(immutable_gaps[0]), search_limit)
            while position >= 0:
                positions.append(position)
                if len(positions) > 128:
                    break
                position = proposed_text.find(gap, position + 1, search_limit)
            if not positions:
                rejection_reason = "immutable_source_gap_changed_or_missing"
                break
            anchor_positions.append(positions)

        if rejection_reason is None:
            solutions = []
            alignment_steps = 0

            def resolve_anchors(index: int, previous_end: int, chosen: list[int]) -> None:
                nonlocal alignment_steps
                alignment_steps += 1
                if len(solutions) > 1 or alignment_steps > 4096:
                    return
                if index == len(anchor_positions):
                    if previous_end <= search_limit:
                        solutions.append(list(chosen))
                    return
                gap = immutable_gaps[index + 1]
                for position in anchor_positions[index]:
                    if position < previous_end or position + len(gap) > search_limit:
                        continue
                    chosen.append(position)
                    resolve_anchors(index + 1, position + len(gap), chosen)
                    chosen.pop()

            resolve_anchors(0, len(immutable_gaps[0]), [])
            if alignment_steps > 4096:
                rejection_reason = "ambiguous_immutable_source_alignment"
            elif len(solutions) == 0:
                rejection_reason = "immutable_source_gaps_out_of_order"
            elif len(solutions) == 1 and not any(
                len(positions) > 128 for positions in anchor_positions
            ):
                alignment_is_unique = True
            elif len(solutions) > 1 or any(len(positions) > 128 for positions in anchor_positions):
                ambiguous_gaps = [
                    gap
                    for gap, positions in zip(immutable_gaps[1:-1], anchor_positions)
                    if len(positions) > 1
                ]
                if any(gap.strip() for gap in ambiguous_gaps):
                    rejection_reason = "ambiguous_immutable_source_alignment"

    if rejection_reason is None and not _line_changes_confined_to_regions(
        original_text,
        proposed_text,
        allowed_regions,
        allow_all_region_start_insertions=alignment_is_unique,
    ):
        rejection_reason = "ambiguous_immutable_source_alignment"

    # Keep source-free diff diagnostics for deciding whether a rejected range
    # is a real edit or merely an alignment boundary.
    def line_starts(text: str) -> list[int]:
        return [0, *(index + 1 for index, char in enumerate(text) if char == "\n" and index + 1 < len(text))]

    original_starts = line_starts(original_text)
    proposed_starts = line_starts(proposed_text)

    def line_at(starts: list[int], text: str, offset: int) -> int:
        return bisect_right(starts, min(max(offset, 0), max(0, len(text) - 1)))

    matcher = SequenceMatcher(a=original_text, b=proposed_text, autojunk=False)
    changed_ranges = []
    for tag, start, end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        original_first = line_at(original_starts, original_text, start)
        original_last = line_at(original_starts, original_text, max(start, end - 1))
        proposed_first = line_at(proposed_starts, proposed_text, new_start)
        proposed_last = line_at(proposed_starts, proposed_text, max(new_start, new_end - 1))
        changed_ranges.append({
            "original_start": original_first,
            "original_end": original_last,
            "proposed_start": proposed_first,
            "proposed_end": proposed_last,
        })

    if rejection_reason:
        return reject(rejection_reason, changed_ranges)
    if diagnostics is not None:
        diagnostics.update(accepted=True, reason="preserved_source_gaps_unchanged")
    return True


def _extract_fix_region(
    code: str,
    language: str,
    issue: dict[str, Any],
    maximum_chars: int,
) -> dict[str, Any]:
    """Choose a complete, line-aligned replacement region and bounded read-only context."""
    lines = code.splitlines(keepends=True)
    if not lines:
        raise ValueError("The selected source file is empty.")

    target_line = _coerce_line_number(issue.get("line", issue.get("line_number")))
    if target_line is None:
        raise ValueError(
            "The finding has no usable source line. Reanalyze the file before requesting a targeted fix."
        )
    end_line_value = issue.get("end_line", target_line)
    target_end_line = (
        target_line if end_line_value is None else _coerce_line_number(end_line_value)
    )
    if target_end_line is None:
        raise ValueError(
            "The finding's source span is invalid. Reanalyze the file before requesting a targeted fix."
        )

    if not 1 <= target_line <= len(lines):
        raise ValueError(
            "The finding has no usable source line. Reanalyze the file before requesting a targeted fix."
        )
    if target_end_line < target_line or target_end_line > len(lines):
        raise ValueError(
            "The finding's source span is invalid. Reanalyze the file before requesting a targeted fix."
        )

    offsets = _line_offsets(code)
    scope_candidates: list[tuple[int, int, int, int]] = []
    statement_candidates: list[tuple[int, int, int, int]] = []
    python_source = language.strip().lower() in {"python", "py"}
    tree = None
    if python_source:
        try:
            tree = ast.parse(code)
        except SyntaxError:
            tree = None

    if tree is not None:
        containing_scopes = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and getattr(node, "lineno", len(lines) + 1) <= target_line
            and getattr(node, "end_lineno", 0) >= target_line
        ]
        if containing_scopes:
            scope = min(
                containing_scopes,
                key=lambda node: getattr(node, "end_lineno", 0) - getattr(node, "lineno", 0),
            )
            scope_candidates.append(_node_span(scope, offsets))
            statement_candidates.extend(
                _node_span(node, offsets)
                for node in ast.walk(scope)
                if isinstance(node, ast.stmt)
                and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and getattr(node, "lineno", len(lines) + 1) <= target_line
                and getattr(node, "end_lineno", 0) >= target_line
            )
        else:
            statement_candidates.extend(
                _node_span(node, offsets)
                for node in tree.body
                if isinstance(node, ast.stmt)
                and getattr(node, "lineno", len(lines) + 1) <= target_line
                and getattr(node, "end_lineno", 0) >= target_line
            )
    elif not python_source:
        parser_region = extract_statement_region(language, code, target_line)
        if parser_region is not None:
            statement_candidates.append(parser_region)

    if not scope_candidates and not statement_candidates:
        statement_candidates.append((
            offsets[target_line - 1],
            offsets[target_end_line],
            target_line,
            target_end_line,
        ))

    selected_scope = next(
        (span for span in scope_candidates if span[1] - span[0] <= maximum_chars),
        None,
    )
    statement_candidates.sort(key=lambda span: (span[1] - span[0], span[2]))
    selected = selected_scope or next(
        (span for span in statement_candidates if span[1] - span[0] <= maximum_chars),
        None,
    )
    if selected is None:
        raise ValueError(
            "The finding's complete code region exceeds the configured AI context limit; "
            "a smaller syntax-safe region could not be identified."
        )
    start, end, start_line, selected_end_line = selected
    original_region = code[start:end]

    if tree is not None:
        import_nodes = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            and not (start_line <= node.lineno <= selected_end_line)
        ]
        import_context = "\n".join(
            f"L{node.lineno}: {code[span[0]:span[1]].rstrip()}"
            for node in import_nodes
            for span in [_node_span(node, offsets)]
        )
    else:
        import_context = ""

    is_import_finding = any(
        "import" in str(issue.get(key, "")).lower()
        for key in ("title", "description", "category", "rule")
    )
    if import_context and len(original_region) + len(import_context) <= maximum_chars:
        context_parts = [f"Read-only imports:\n{import_context}"]
    elif is_import_finding and len(import_context) + len(original_region) > maximum_chars:
        raise ValueError(
            "The finding depends on import context that exceeds the configured AI context limit."
        )
    else:
        context_parts = []

    if python_source and tree is not None and selected_end_line - start_line > 1:
        surrounding_ranges = [(start_line - 8, start_line - 1), (selected_end_line + 1, selected_end_line + 8)]
    else:
        surrounding_ranges = [(max(1, target_line - 12), min(len(lines), target_end_line + 12))]

    for first, last in surrounding_ranges:
        first = max(1, first)
        last = min(len(lines), last)
        if first > last:
            continue
        block = _format_context(lines, first, last)
        candidate_context = "\n".join((*context_parts, f"Read-only surrounding context:\n{block}"))
        if len(original_region) + len(candidate_context) <= maximum_chars:
            context_parts.append(f"Read-only surrounding context:\n{block}")

    context = "\n".join(context_parts)
    return {
        "start": start,
        "end": end,
        "start_line": start_line,
        "end_line": selected_end_line,
        "original_region": original_region,
        "context": context,
    }


def auto_fix_finding(
    code: str,
    language: str,
    issue: dict[str, Any],
    filename: str,
    finding_id: str,
    *,
    allow_invalid_preview: bool = False,
) -> dict[str, Any]:
    """Generate a replacement for one safe region and map it back to the full source."""
    logger.info(
        "[auto_fix] request_mode=single_finding language=%s findings_received=1 finding_id=%s",
        language,
        _safe_finding_identifier({"finding_id": finding_id}, 0),
    )
    limit = _fix_context_limit()
    try:
        region = _extract_fix_region(code, language, issue, limit)
    except ValueError as exc:
        return _fallback(
            code,
            str(exc),
            language,
            language,
            False,
        )

    bounded_issue = {
        key: issue[key][:800] if isinstance(issue.get(key), str) else issue[key]
        for key in (
            "title",
            "description",
            "explanation",
            "recommendation",
            "severity",
            "category",
            "source",
            "rule",
            "rule_id",
            "line",
            "end_line",
            "column",
        )
        if key in issue
    }
    bounded_issue["finding_id"] = finding_id
    bounded_issue["file_path"] = filename
    bounded_issue["selected_region_lines"] = (
        f"{region['start_line']}-{region['end_line']}"
    )
    logger.info(
        "[auto_fix] request_mode=single_finding language=%s valid_editable_regions=1 "
        "selected_regions=[{'id': '%s', 'lines': '%s-%s'}]",
        language,
        _safe_finding_identifier({"finding_id": finding_id}, 0),
        region["start_line"],
        region["end_line"],
    )
    proposal = auto_fix_code(
        code=region["original_region"],
        language=language,
        issues=[bounded_issue],
        filename=filename,
        context=region["context"],
        targeted_region=True,
    )
    replacement = proposal["fixed_code"]
    if proposal.get("ai_available"):
        original_region = region["original_region"]
        replacement = _preserve_source_formatting(original_region, replacement)

    full_proposal = code[:region["start"]] + replacement + code[region["end"]:]
    syntax_valid = source_parser_status(language, full_proposal)
    if proposal.get("ai_available") and syntax_valid is False and not allow_invalid_preview:
        return _fallback(
            code,
            f"The generated {language} code failed syntax validation; the original source was preserved.",
            language,
            language,
            False,
        )
    changes = calculate_change_hunks(code, full_proposal)
    proposal.update(
        fixed_code=full_proposal,
        changes=changes,
        change_count=len(changes),
        original_region=region["original_region"],
        replacement_region=replacement,
        patch_start=region["start"],
        patch_end=region["end"],
        patch_start_line=region["start_line"],
        patch_end_line=region["end_line"],
        context=region["context"],
        finding_id=finding_id,
        syntax_valid=syntax_valid,
    )
    return proposal


def _validate_region_splices(
    original: str,
    proposed: str,
    splices: list[dict[str, Any]],
) -> tuple[bool, str]:
    cursor = 0
    expected_parts = []
    for splice in splices:
        start = splice["start"]
        end = splice["end"]
        replacement = splice["replacement"]
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
            or not isinstance(replacement, str)
            or start < cursor
            or end < start
            or end > len(original)
        ):
            return False, "invalid_or_overlapping_splice"
        expected_parts.extend((original[cursor:start], replacement))
        cursor = end
    expected_parts.append(original[cursor:])
    if "".join(expected_parts) != proposed:
        return False, "source_outside_authorized_splices_changed"
    return True, "authorized_splices_match"


def auto_fix_findings(
    code: str,
    language: str,
    issues: list[dict[str, Any]],
    filename: str = "code.cpp",
) -> dict[str, Any]:
    """Generate per-region replacements for a bulk same-language fix request."""
    source_fingerprint = hashlib.sha256(code.encode("utf-8")).hexdigest()[:12]
    logger.info(
        "[auto_fix] request_mode=bulk language=%s findings_received=%d source_fingerprint=%s",
        language,
        len(issues),
        source_fingerprint,
    )
    if source_parser_status(language, code) is not True:
        logger.warning(
            "[auto_fix] request_mode=bulk validation_stage=parser_region_calculation "
            "outcome=rejected reason=original_source_parser_unavailable_or_invalid "
            "final_source_differs=false source_fingerprint=%s",
            source_fingerprint,
        )
        return _fallback(
            code,
            "The original source could not be mapped to parser-validated finding regions; "
            "the original source was preserved.",
            language,
            language,
            False,
        )

    actionable = [
        issue for issue in issues
        if isinstance(issue, dict) and issue.get("severity") != "info"
    ]
    if not actionable:
        return auto_fix_code(code, language, issues, filename=filename, request_mode="bulk")

    located = []
    unlocated = []
    for index, issue in enumerate(actionable):
        region = _parser_finding_region(code, language, issue)
        if region is None:
            unlocated.append((index, issue))
        else:
            located.append((region[0], region[1], index, issue))
    if unlocated:
        logger.warning(
            "[auto_fix] request_mode=bulk validation_stage=parser_region_calculation "
            "outcome=skipped_unlocated findings=%s source_fingerprint=%s",
            [
                {
                    "id": _safe_finding_identifier(issue, index),
                    "line": _coerce_line_number(issue.get("line", issue.get("line_number"))),
                    "end_line": _coerce_line_number(issue.get("end_line")),
                }
                for index, issue in unlocated
            ],
            source_fingerprint,
        )
    if not located:
        return _fallback(
            code,
            "No selected finding has a valid parser-backed source region; "
            "the original source was preserved.",
            language,
            language,
            False,
        )

    located.sort(key=lambda item: (item[0], item[1], item[2]))
    groups: list[dict[str, Any]] = []
    for start_line, end_line, index, issue in located:
        if groups and start_line <= groups[-1]["end_line"] + 1:
            groups[-1]["end_line"] = max(groups[-1]["end_line"], end_line)
            groups[-1]["findings"].append((index, issue, start_line, end_line))
        else:
            groups.append({
                "start_line": start_line,
                "end_line": end_line,
                "findings": [(index, issue, start_line, end_line)],
            })

    lines = code.splitlines(keepends=True)
    offsets = _line_offsets(code)
    for group in groups:
        group["start"] = offsets[group["start_line"] - 1]
        group["end"] = offsets[group["end_line"]]
        group["finding_ids"] = [
            _safe_finding_identifier(issue, index)
            for index, issue, _, _ in group["findings"]
        ]
    logger.info(
        "[auto_fix] request_mode=bulk language=%s findings_received=%d "
        "valid_editable_regions=%d skipped_unlocated=%d selected_regions=%s "
        "source_fingerprint=%s",
        language,
        len(issues),
        len(groups),
        len(unlocated),
        [
            {
                "ids": group["finding_ids"],
                "start_line": group["start_line"],
                "end_line": group["end_line"],
            }
            for group in groups
        ],
        source_fingerprint,
    )

    splices = []
    for group in groups:
        original_region = code[group["start"]:group["end"]]
        localized_issues = []
        for index, issue, issue_start, issue_end in group["findings"]:
            localized = {
                key: value[:800] if isinstance(value, str) else value
                for key, value in issue.items()
                if key in {
                    "title", "description", "explanation", "recommendation",
                    "severity", "category", "source", "rule", "rule_id", "column",
                }
            }
            issue_line = _coerce_line_number(issue.get("line", issue.get("line_number")))
            localized["line"] = issue_line - group["start_line"] + 1
            if issue.get("end_line") is not None:
                issue_end_line = _coerce_line_number(issue["end_line"])
                if issue_end_line is None:
                    return _fallback(
                        code,
                        "A selected finding has an invalid source span; the original source was preserved.",
                        language,
                        language,
                        False,
                    )
                localized["end_line"] = issue_end_line - group["start_line"] + 1
            localized["finding_id"] = _safe_finding_identifier(issue, index)
            localized["selected_region_lines"] = (
                f"{issue_start - group['start_line'] + 1}-"
                f"{issue_end - group['start_line'] + 1}"
            )
            localized_issues.append(localized)

        context_start = max(1, group["start_line"] - 3)
        context_end = min(len(lines), group["end_line"] + 3)
        context = _format_context(lines, context_start, context_end)
        proposal = auto_fix_code(
            code=original_region,
            language=language,
            issues=localized_issues,
            filename=filename,
            context=f"Read-only context from the original file:\n{context}",
            targeted_region=True,
            request_mode="bulk",
        )
        if not proposal.get("ai_available"):
            return _fallback(
                code,
                proposal.get("error")
                or "A targeted replacement could not be generated; the original source was preserved.",
                language,
                language,
                False,
            )

        replacement = proposal["fixed_code"]
        replacement = _preserve_source_formatting(original_region, replacement)
        splices.append({
            "start": group["start"],
            "end": group["end"],
            "replacement": replacement,
            "finding_ids": group["finding_ids"],
            "start_line": group["start_line"],
            "end_line": group["end_line"],
        })

    proposed = code
    for splice in reversed(splices):
        proposed = proposed[:splice["start"]] + splice["replacement"] + proposed[splice["end"]:]

    splices_valid, splice_reason = _validate_region_splices(code, proposed, splices)
    logger.info(
        "[auto_fix] request_mode=bulk validation_stage=targeted_region_splice_validation "
        "outcome=%s reason=%s final_source_differs=%s source_fingerprint=%s",
        "accepted" if splices_valid else "rejected",
        splice_reason,
        proposed != code,
        source_fingerprint,
    )
    if not splices_valid:
        return _fallback(
            code,
            "The generated changes extend beyond the selected finding regions; "
            "the original source was preserved.",
            language,
            language,
            False,
        )

    final_parser_status = source_parser_status(language, proposed)
    logger.info(
        "[auto_fix] request_mode=bulk validation_stage=final_parser_validation "
        "outcome=%s final_source_differs=%s source_fingerprint=%s",
        "accepted" if final_parser_status is True else "rejected",
        proposed != code,
        source_fingerprint,
    )
    if final_parser_status is not True:
        return _fallback(
            code,
            f"The generated {language} code failed syntax validation; the original source was preserved.",
            language,
            language,
            False,
        )

    return {
        "fixed_code": proposed,
        "changes": calculate_change_hunks(code, proposed),
        "change_count": len(calculate_change_hunks(code, proposed)),
        "summary": (
            "A code proposal was generated. Selected findings require re-analysis before "
            "they can be reported as resolved."
            if proposed != code
            else "No code changes were generated; no corrections are reported as applied."
        ),
        "ai_available": True,
        "error": None,
        "source_language": language,
        "target_language": language,
        "is_conversion": False,
        "unlocated_issue_count": len(unlocated),
    }


# ── Dynamic system prompt ─────────────────────────────────────────────────────

def _build_system_prompt(source_lang: str, target_lang: str, targeted_region: bool = False) -> str:
    is_conversion = source_lang.lower() != target_lang.lower()

    if is_conversion:
        header = (
            f"You are a code CONVERSION and correction assistant.\n"
            f"The original code is written in {source_lang}.\n"
            f"The user's SELECTED TARGET LANGUAGE is {target_lang}.\n\n"
            f"YOUR PRIMARY TASK: Convert the code FROM {source_lang} TO {target_lang} "
            f"and fix all detected issues.\n\n"
            f"CRITICAL LANGUAGE RULES:\n"
            f"- The output MUST be valid, idiomatic {target_lang} code.\n"
            f"- Do NOT return {source_lang} code.\n"
            f"- Do NOT preserve {source_lang} syntax.\n"
            f"- Do NOT mix {source_lang} and {target_lang}.\n"
            f"- Use {target_lang} standard libraries, naming conventions, and idioms.\n"
        )
    else:
        header = (
            f"You are a code CORRECTION assistant.\n"
            f"The code is written in {target_lang}.\n"
            f"Fix all detected issues while keeping the code in {target_lang}.\n\n"
            f"CRITICAL LANGUAGE RULES:\n"
            f"- The output MUST remain valid {target_lang} code.\n"
            f"- Do NOT change the programming language.\n"
        )

    target_rules = (
        "\nTARGETED REGION RULES:\n"
        "- The supplied source code is only the selected replacement region, not the complete file.\n"
        "- Return the complete corrected replacement for that exact region.\n"
        "- Use read-only context only to understand surrounding code; do not include it in the replacement.\n"
        "- Make the smallest change that resolves the selected finding; preserve all other behavior and comments.\n"
        "- Match the source indentation and newline style; do not reformat unchanged code.\n"
        if targeted_region else ""
    )
    return header + target_rules + """
GENERAL RULES (always apply):
1. Respond ONLY with valid JSON — no markdown fences, no prose outside the JSON.
2. Return this EXACT schema:
{
  "corrected_code": "<complete corrected source code — NO markdown fences inside this string>",
  "changes": [
    {
      "issue": "<issue that was fixed or conversion made>",
      "change": "<what was changed and why>"
    }
  ],
  "summary": "<2-3 sentence summary of all corrections and/or conversions>"
}
3. Fix ONLY critical, error, and warning severity issues.
4. Do NOT change code just because of "info" severity style suggestions.
5. Info-level items (missing docstrings, type hints, print() calls) are OPTIONAL.
   If ALL issues are info-severity, return the original code UNCHANGED.
6. Do NOT remove functionality to hide errors.
7. Do NOT add markdown code fences (``` or ```language) anywhere in corrected_code.
8. For hardcoded credentials, preserve their real usage while migrating required values to environment-variable access. If the credential assignment is unused, remove the assignment instead of adding an unused environment-variable assignment. Do not add unused variables or imports.
9. Never execute, interpret, or simulate the code.
10. If the code is functionally correct with no real bugs/security issues, say so in
    the summary and return the original code with an empty changes array.
"""


# ── Groq client ───────────────────────────────────────────────────────────────

def _get_client() -> Groq | None:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        logger.warning("[auto_fix] GROQ_API_KEY not set.")
        return None
    return Groq(api_key=key, max_retries=0)


_GEMINI_AUTOFIX_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "corrected_code": {"type": "STRING"},
        "changes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "issue": {"type": "STRING"},
                    "change": {"type": "STRING"},
                },
                "required": ["issue", "change"],
            },
        },
        "summary": {"type": "STRING"},
    },
    "required": ["corrected_code"],
    "propertyOrdering": ["corrected_code", "changes", "summary"],
}


def _request_gemini_response(
    system_prompt: str,
    user_prompt: str,
    source_code: str = "",
) -> str | None:
    """Request a JSON Auto-Fix proposal from Gemini without logging request data."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning("[auto_fix] Gemini backup unavailable: GEMINI_API_KEY is not set.")
        return None

    model = (
        os.getenv("GEMINI_AUTOFIX_MODEL", "").strip()
        or DEFAULT_GEMINI_AUTOFIX_MODEL
    )
    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config={
                "system_instruction": system_prompt,
                "temperature": 0.1,
                "max_output_tokens": MAX_FIX_COMPLETION_TOKENS,
                "response_mime_type": "application/json",
                "response_schema": _GEMINI_AUTOFIX_RESPONSE_SCHEMA,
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
        if finish_reason == "MAX_TOKENS":
            logger.warning(
                "[auto_fix] Gemini response truncated  model=%s  finish_reason=%s  "
                "max_tokens=%d  completion_tokens=%s",
                model,
                finish_reason,
                MAX_FIX_COMPLETION_TOKENS,
                completion_tokens,
            )
            raise _AutoFixResponseTruncated("gemini")
        raw = getattr(response, "text", None)
        logger.info(
            "[auto_fix] Gemini response received  model=%s  finish_reason=%s  "
            "max_tokens=%d  completion_tokens=%s  response_chars=%d",
            model,
            finish_reason,
            MAX_FIX_COMPLETION_TOKENS,
            completion_tokens,
            len(raw) if isinstance(raw, str) else 0,
        )
    except _AutoFixResponseTruncated:
        raise
    except Exception as exc:  # noqa: BLE001
        diagnostics = gemini_error_diagnostics(
            exc,
            model=model,
            source_code=source_code,
            prompt=user_prompt,
        )
        logger.warning(
            "[auto_fix] Gemini backup request failed  error_type=%s  model=%s  "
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
        return None

    if not isinstance(raw, str) or not raw.strip():
        logger.warning("[auto_fix] Gemini backup returned an empty or malformed response.")
        return None
    return raw


def _retryable_groq_failure(exc: Exception) -> bool:
    if isinstance(exc, (AuthenticationError, RateLimitError, APITimeoutError)):
        return True
    if isinstance(exc, APIResponseValidationError):
        return False
    if isinstance(exc, APIStatusError):
        status_code = getattr(exc, "status_code", None)
        return status_code == 408 or (isinstance(status_code, int) and status_code >= 500)
    return isinstance(exc, APIError)


def _request_with_gemini_fallback(
    client: Groq | None,
    model: str,
    system_prompt: str,
    user_prompt: str,
    source_code: str = "",
    provider_used: dict[str, str] | None = None,
) -> str | None:
    """Use Groq first and try Gemini only for absent credentials or provider failures."""
    if client is None:
        raw = _request_gemini_response(system_prompt, user_prompt, source_code)
        if isinstance(raw, str) and raw.strip() and provider_used is not None:
            provider_used["provider"] = "Gemini"
        return raw if isinstance(raw, str) and raw.strip() else ""

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=MAX_FIX_COMPLETION_TOKENS,
        )
        choices = getattr(response, "choices", None)
        choice = choices[0] if choices else None
        finish_reason = normalize_finish_reason(
            getattr(choice, "finish_reason", None)
        ).lower()
        usage = getattr(response, "usage", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
        if (
            not isinstance(completion_tokens, int)
            or isinstance(completion_tokens, bool)
            or completion_tokens < 0
        ):
            completion_tokens = "unavailable"
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None)
        logger.info(
            "[auto_fix] Groq response received  model=%s  finish_reason=%s  "
            "max_tokens=%d  completion_tokens=%s  response_chars=%d",
            model,
            finish_reason,
            MAX_FIX_COMPLETION_TOKENS,
            completion_tokens,
            len(content) if isinstance(content, str) else 0,
        )
        if finish_reason == "length":
            logger.warning(
                "[auto_fix] Groq response truncated  finish_reason=%s",
                finish_reason,
            )
            raise _AutoFixResponseTruncated("groq")
        if isinstance(content, str) and content.strip():
            if provider_used is not None:
                provider_used["provider"] = "Groq"
            return content

        refusal_present = bool(getattr(message, "refusal", None))
        logger.warning(
            "[auto_fix] Groq returned no usable response; attempting Gemini backup "
            "finish_reason=%s refusal_present=%s",
            finish_reason,
            refusal_present,
        )
        raw = _request_gemini_response(system_prompt, user_prompt, source_code)
        if isinstance(raw, str) and raw.strip():
            if provider_used is not None:
                provider_used["provider"] = "Gemini"
            return raw
        logger.warning("[auto_fix] Gemini backup returned no usable response.")
        return ""
    except (AuthenticationError, RateLimitError, APITimeoutError, APIError) as exc:
        if not _retryable_groq_failure(exc):
            raise
        logger.warning(
            "[auto_fix] Groq provider failure; attempting Gemini backup  error_type=%s",
            type(exc).__name__,
        )
        raw = _request_gemini_response(system_prompt, user_prompt, source_code)
        if isinstance(raw, str) and raw.strip():
            if provider_used is not None:
                provider_used["provider"] = "Gemini"
            return raw
        raise


def _rate_limit_message(exc: RateLimitError) -> tuple[str, str | None, str | None]:
    """Return a safe quota explanation and the reported wait, without retrying."""
    body = exc.body if isinstance(exc.body, dict) else {}
    error_body = body.get("error", body)
    provider_message = (
        error_body.get("message", "")
        if isinstance(error_body, dict)
        else ""
    )
    normalized_message = str(provider_message).lower()
    quota_patterns = (
        (("requests per minute", "request per minute", "rpm"), "requests per minute (RPM)", "requests"),
        (("requests per day", "request per day", "rpd"), "requests per day (RPD)", "requests"),
        (("tokens per minute", "token per minute", "tpm"), "tokens per minute (TPM)", "tokens"),
        (("tokens per day", "token per day", "tpd"), "tokens per day (TPD)", "tokens"),
    )
    quota_label = None
    quota_kind = None
    for phrases, label, kind in quota_patterns:
        if any(phrase in normalized_message for phrase in phrases):
            quota_label = label
            quota_kind = kind
            break

    headers = exc.response.headers if exc.response is not None else {}

    def parse_wait(value: str | None) -> float | None:
        if not value:
            return None
        try:
            parsed = float(value)
            return max(0.0, parsed) if math.isfinite(parsed) else None
        except ValueError:
            pass
        try:
            reset_at = parsedate_to_datetime(value)
            if reset_at.tzinfo is None:
                reset_at = reset_at.replace(tzinfo=timezone.utc)
            return max(0.0, (reset_at - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass

        duration = re.fullmatch(
            r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?",
            value.strip().lower(),
        )
        if not duration or not any(duration.groups()):
            return None
        hours, minutes, seconds = (float(part or 0) for part in duration.groups())
        return hours * 3600 + minutes * 60 + seconds

    reset_headers = (
        [headers.get("x-ratelimit-reset-requests")]
        if quota_kind == "requests"
        else [headers.get("x-ratelimit-reset-tokens")]
        if quota_kind == "tokens"
        else [
            headers.get("x-ratelimit-reset-requests"),
            headers.get("x-ratelimit-reset-tokens"),
        ]
    )
    reset_headers.append(headers.get("x-ratelimit-reset"))
    waits = [
        wait for wait in (
            parse_wait(headers.get("retry-after")),
            *(parse_wait(value) for value in reset_headers),
        )
        if wait is not None
    ]
    wait_message = None
    if waits:
        wait_seconds = math.ceil(max(waits))
        wait_message = f"Retry in about {wait_seconds} second{'s' if wait_seconds != 1 else ''}."

    message = "Groq rate limit reached"
    if quota_label:
        message += f" ({quota_label})"
    if wait_message:
        message += f". {wait_message}"
    else:
        message += ". Groq did not provide a retry time; check your quota reset before trying again."
    return message + " No automatic retry was made.", wait_message, quota_label


# ── Main entry point ──────────────────────────────────────────────────────────

def auto_fix_code(
    code: str,
    language: str,              # TARGET language (user's selection)
    issues: list[dict],
    filename: str = "code.py",
    source_language: str = "",  # actual language of the submitted code (may differ)
    model: str = DEFAULT_FIX_MODEL,
    *,
    context: str = "",
    targeted_region: bool = False,
    request_mode: str | None = None,
    validation_feedback: str = "",
    source_gap_retry: bool = False,
) -> dict[str, Any]:
    """
    language        = target language the user SELECTED
    source_language = language the submitted code is ACTUALLY written in
                      (leave empty when same as target)

    When they differ → conversion task (e.g. Python → C++)
    When same        → correction task (fix issues, same language)
    """
    target_lang = language.strip() or "Python"
    src_lang    = source_language.strip() or target_lang
    is_conv     = src_lang.lower() != target_lang.lower()
    request_mode = request_mode or ("single_finding" if targeted_region else "bulk")

    logger.info(
        "[auto_fix] request_mode=%s language=%s source_language=%s conversion=%s "
        "findings_received=%d source_fingerprint=%s",
        request_mode,
        target_lang,
        src_lang,
        is_conv,
        len(issues),
        hashlib.sha256(code.encode("utf-8")).hexdigest()[:12],
    )

    client = _get_client()
    if client is None:
        logger.warning(
            "[auto_fix] request_mode=%s language=%s groq_client_unavailable=true "
            "attempting_backup_provider=true",
            request_mode,
            target_lang,
        )

    request_context_chars = len(code) + len(context) + len(validation_feedback)
    if len(code) > MAX_CODE_CHARS or request_context_chars > _fix_context_limit():
        return _fallback(
            code,
            "The selected source and context exceed the configured AI fix request limit. "
            "No partial correction was generated.",
            src_lang,
            target_lang,
            is_conv,
        )
    code_for_prompt = redact_credential_values(code)

    # Separate real issues from optional style tips
    real_issues = [i for i in issues if i.get("severity") not in ("info",)]
    info_issues = [i for i in issues if i.get("severity") == "info"]
    unlocated_issue_count = 0
    editable_regions: list[dict[str, Any]] = []
    original_parser_status = (
        source_parser_status(target_lang, code)
        if not targeted_region and not is_conv
        else None
    )
    if (
        real_issues
        and not targeted_region
        and not is_conv
        and original_parser_status is True
    ):
        selected_real_issues = real_issues
        located_issues = []
        unlocated_indexes = []
        for index, issue in enumerate(selected_real_issues):
            region = _parser_finding_region(code, target_lang, issue)
            if region is None:
                unlocated_indexes.append(index)
            else:
                located_issues.append(issue)
                editable_regions.append({
                    "id": _safe_finding_identifier(issue, index),
                    "start_line": region[0],
                    "end_line": region[1],
                })
        unlocated_issue_count = len(unlocated_indexes)
        real_issues = located_issues
        if unlocated_indexes:
            unlocated_details = [
                {
                    "index": index,
                    "id": _safe_finding_identifier(selected_real_issues[index], index),
                    "line": _coerce_line_number(
                        selected_real_issues[index].get(
                            "line",
                            selected_real_issues[index].get("line_number"),
                        )
                    ),
                    "end_line": _coerce_line_number(
                        selected_real_issues[index].get("end_line")
                    ),
                }
                for index in unlocated_indexes
            ]
            logger.warning(
                "[auto_fix] skipped findings without parser-backed regions "
                "source_fingerprint=%s finding_locations=%s",
                hashlib.sha256(code.encode("utf-8")).hexdigest()[:12],
                unlocated_details,
            )
        if not real_issues:
            return _fallback(
                code,
                "No selected finding has a valid parser-backed source region; "
                "the original source was preserved.",
                src_lang,
                target_lang,
                is_conv,
            )
    if not targeted_region and not is_conv and original_parser_status is True:
        logger.info(
            "[auto_fix] request_mode=%s language=%s findings_received=%d "
            "actionable_findings=%d valid_editable_regions=%d skipped_unlocated=%d "
            "selected_regions=%s source_fingerprint=%s",
            request_mode,
            target_lang,
            len(issues),
            len(real_issues),
            len(editable_regions),
            unlocated_issue_count,
            editable_regions,
            hashlib.sha256(code.encode("utf-8")).hexdigest()[:12],
        )
    has_real_issues = len(real_issues) > 0

    if not issues:
        issues_text = (
            f"No specific issues listed. "
            + (f"Convert to {target_lang} and fix any obvious critical/error/warning problems." if is_conv
               else f"Fix any obvious bugs or security issues. Do NOT change working code.")
        )
    elif not has_real_issues:
        # Only info/style issues — code is functionally correct
        issues_text = (
            f"IMPORTANT: All {len(info_issues)} issue(s) listed are INFO severity (optional style tips only).\n"
            f"The code is functionally correct. Return the original code UNCHANGED.\n"
            f"Do NOT modify working code for style reasons.\n"
            f"Issues (for reference only, do NOT fix):\n{json.dumps(info_issues, indent=2)}"
        )
    else:
        issues_text = (
            f"Fix ONLY these {len(real_issues)} real issue(s) (critical/error/warning):\n"
            f"{json.dumps(real_issues, indent=2)}\n\n"
            f"NOTE: There are also {len(info_issues)} info-level style suggestion(s) — "
            f"ignore them unless they are directly related to a real bug."
        )
        if unlocated_issue_count:
            issues_text += (
                f"\n\n{unlocated_issue_count} other finding(s) had no valid parser-backed "
                "source region. Do not modify code for those findings."
            )

    edit_scope_text = ""
    if editable_regions and not is_conv:
        region_lines = "\n".join(
            f"- finding {region['id']}: lines {region['start_line']}-{region['end_line']}"
            for region in editable_regions
        )
        edit_scope_text = (
            "\n\nPARSER-VALIDATED EDITABLE REGIONS:\n"
            f"{region_lines}\n"
            "Only make the selected fixes inside these ranges. Preserve all source text "
            "outside these ranges, including comments, whitespace, and blank lines. "
            "Do not reformat the file or edit unrelated code. Return the complete source file."
        )

    task_line = (
        f"Convert this {src_lang} code to {target_lang} and fix real issues. "
        f"Output MUST be valid {target_lang}."
        if is_conv else
        (f"Fix the real bugs/security issues in this {target_lang} code. Output MUST remain valid {target_lang}."
         if has_real_issues else
         f"The {target_lang} code below is functionally correct. Return it unchanged.")
    )

    user_prompt = f"""\
SOURCE LANGUAGE: {src_lang}
TARGET LANGUAGE: {target_lang}
FILE: {filename}

TASK: {task_line}

ISSUES TO FIX:
{issues_text}
{edit_scope_text}

SOURCE CODE:
{code_for_prompt}

READ-ONLY CONTEXT:
{context or "(none)"}

STATIC VALIDATION FEEDBACK:
{validation_feedback or "(none)"}

Return the JSON object. corrected_code MUST be valid {target_lang}.
"""

    try:
        system_prompt = _build_system_prompt(src_lang, target_lang, targeted_region)
        prompt_bytes = len(system_prompt.encode("utf-8")) + len(user_prompt.encode("utf-8"))
        prompt_budget = (
            GROQ_CONTEXT_WINDOW_TOKENS
            - MAX_FIX_COMPLETION_TOKENS
            - FIX_CONTEXT_SAFETY_MARGIN_TOKENS
        )
        if prompt_bytes > prompt_budget:
            return _fallback(
                code,
                "The fix prompt plus reserved completion tokens exceeds the model's safe context budget.",
                src_lang,
                target_lang,
                is_conv,
            )
        logger.info(
            "[auto_fix] request_mode=%s language=%s provider_called=true "
            "valid_editable_regions=%d",
            request_mode,
            target_lang,
            len(editable_regions),
        )
        provider_used: dict[str, str] = {}
        try:
            raw = _request_with_gemini_fallback(
                client,
                model,
                system_prompt,
                user_prompt,
                source_code=code,
                provider_used=provider_used,
            )
        except _AutoFixResponseTruncated as exc:
            logger.warning(
                "[auto_fix] provider response truncated  provider=%s retrying=%s",
                exc.provider,
                not source_gap_retry,
            )
            if source_gap_retry:
                result = _fallback(
                    code,
                    "The AI response was truncated; the original source was preserved.",
                    src_lang,
                    target_lang,
                    is_conv,
                )
                result["proposal_status"] = "rejected"
                return result
            retry_feedback = "\n\n".join(
                feedback
                for feedback in (
                    validation_feedback,
                    _SOURCE_GAP_RETRY_INSTRUCTIONS,
                    _OUTPUT_TRUNCATION_RETRY_INSTRUCTIONS,
                )
                if feedback
            )
            return auto_fix_code(
                code,
                language,
                issues,
                filename=filename,
                source_language=source_language,
                model=model,
                context=context,
                targeted_region=targeted_region,
                request_mode=request_mode,
                validation_feedback=retry_feedback,
                source_gap_retry=True,
            )
        if raw is None:
            return _fallback(
                code,
                "GROQ_API_KEY is not configured and the Gemini backup is unavailable.",
                src_lang,
                target_lang,
                is_conv,
            )
        logger.info(
            "[auto_fix] request_mode=%s language=%s provider_response_received=true "
            "response_chars=%d",
            request_mode,
            target_lang,
            len(raw),
        )
        allow_empty = (
            targeted_region
            and target_lang.lower() in {"python", "py"}
            and _is_python_import_only_region(code)
            and bool(real_issues)
            and all(_is_unused_import_finding(issue) for issue in real_issues)
        )
        result = _parse(raw, code, allow_empty=allow_empty)
        if (
            result.get("ai_available")
            and editable_regions
            and not targeted_region
            and not is_conv
        ):
            first_editable_line = min(
                region["start_line"] for region in editable_regions
            )
            original_prefix = "".join(
                code.splitlines(keepends=True)[:first_editable_line - 1]
            )
            redacted_prefix = "".join(
                code_for_prompt.splitlines(keepends=True)[:first_editable_line - 1]
            )
            candidate = result["fixed_code"]
            if (
                redacted_prefix
                and redacted_prefix != original_prefix
                and candidate.startswith(redacted_prefix)
            ):
                result["fixed_code"] = (
                    original_prefix + candidate[len(redacted_prefix):]
                )
                logger.info(
                    "[auto_fix] restored unchanged redacted immutable prefix "
                    "line_count=%d",
                    first_editable_line - 1,
                )
        result.setdefault("proposal_status", "unavailable")
        logger.info(
            "[auto_fix] request_mode=%s response_extraction=%s ai_available=%s "
            "reason=%s final_source_differs=%s",
            request_mode,
            "success" if result.get("ai_available") else "rejected",
            result.get("ai_available", False),
            "valid_response" if result.get("ai_available") else "invalid_provider_response",
            result.get("fixed_code", code) != code,
        )
        if result.get("ai_available"):
            result["fixed_code"] = _preserve_source_formatting(
                code,
                result["fixed_code"],
            )
            syntax_valid = (
                None
                if targeted_region
                else source_parser_status(target_lang, result["fixed_code"])
            )
            syntax_log = logger.info if syntax_valid is not False else logger.warning
            syntax_log(
                "[auto_fix] request_mode=%s validation_stage=parser_syntax_validation "
                "outcome=%s final_source_differs=%s",
                request_mode,
                "accepted" if syntax_valid is not False else "rejected",
                result["fixed_code"] != code,
            )
            if syntax_valid is False:
                logger.warning(
                    "[auto_fix] request_mode=%s validation_stage=parser_syntax_validation "
                    "outcome=rejected reason=invalid_syntax final_source_differs=%s",
                    request_mode,
                    result["fixed_code"] != code,
                )
                result = _fallback(
                    code,
                    f"The generated {target_lang} code failed syntax validation; the original source was preserved.",
                    src_lang,
                    target_lang,
                    is_conv,
                )
                result["proposal_status"] = "rejected"
            elif (
                not targeted_region
                and not is_conv
                and result["fixed_code"] != code
                and original_parser_status is not None
            ):
                validation_diagnostics: dict[str, Any] = {}
                regions_valid = _changes_confined_to_findings(
                    code,
                    result["fixed_code"],
                    target_lang,
                    real_issues,
                    diagnostics=validation_diagnostics,
                )
                validation_log = logger.info if regions_valid else logger.warning
                validation_log(
                    "[auto_fix] request_mode=%s validation_stage=preserved_source_gap_validation "
                    "outcome=%s reason=%s final_source_differs=true source_fingerprint=%s",
                    request_mode,
                    "accepted" if regions_valid else "rejected",
                    validation_diagnostics.get("reason", "unknown"),
                    hashlib.sha256(code.encode("utf-8")).hexdigest()[:12],
                )
                if not regions_valid:
                    rejection_reason = validation_diagnostics.get("reason")
                    source_gap_rejections = {
                        "immutable_prefix_changed",
                        "immutable_suffix_changed_or_truncated",
                        "immutable_source_gap_changed_or_missing",
                        "immutable_source_gaps_out_of_order",
                        "ambiguous_immutable_source_alignment",
                    }
                    if not source_gap_retry and rejection_reason in source_gap_rejections:
                        logger.warning(
                            "[auto_fix] request_mode=%s validation_stage="
                            "preserved_source_gap_validation retrying=true reason=%s",
                            request_mode,
                            rejection_reason,
                        )
                        retry_instructions = _SOURCE_GAP_RETRY_INSTRUCTIONS
                        if rejection_reason == "immutable_prefix_changed":
                            first_editable_line = min(
                                region["start_line"] for region in editable_regions
                            )
                            if first_editable_line > 1:
                                prefix_end_line = first_editable_line - 1
                                retry_instructions += (
                                    f" The previous candidate changed or omitted immutable "
                                    f"prefix lines 1-{prefix_end_line}. Copy those lines "
                                    "exactly from SOURCE CODE; do not omit leading declarations, "
                                    "decorators, function or class definitions, comments, blank "
                                    "lines, or indentation. Return the complete file, not only "
                                    "a function body."
                                )
                        retry_feedback = "\n\n".join(
                            feedback
                            for feedback in (
                                validation_feedback,
                                retry_instructions,
                            )
                            if feedback
                        )
                        return auto_fix_code(
                            code,
                            language,
                            issues,
                            filename=filename,
                            source_language=source_language,
                            model=model,
                            context=context,
                            targeted_region=targeted_region,
                            request_mode=request_mode,
                            validation_feedback=retry_feedback,
                            source_gap_retry=True,
                        )
                    result = _fallback(
                        code,
                        "The generated changes extend beyond the selected finding regions; the original source was preserved.",
                        src_lang,
                        target_lang,
                        is_conv,
                    )
                    result["proposal_status"] = "rejected"

            if result.get("ai_available"):
                result["changes"] = []
                result["summary"] = (
                    "A code proposal was generated. Selected findings require re-analysis before they can be reported as resolved."
                    if result["fixed_code"] != code
                    else "No code changes were generated; no corrections are reported as applied."
                )
                if unlocated_issue_count:
                    result["unlocated_issue_count"] = unlocated_issue_count
        result.update(source_language=src_lang, target_language=target_lang, is_conversion=is_conv)
        if provider_used:
            result["provider"] = provider_used["provider"]
        result["changes"] = calculate_change_hunks(code, result.get("fixed_code", code))
        result["change_count"] = len(result["changes"])
        return result

    except AuthenticationError:
        return _fallback(code, "Groq authentication failed.", src_lang, target_lang, is_conv)
    except RateLimitError as exc:
        message, wait_message, quota_label = _rate_limit_message(exc)
        logger.warning(
            "[auto_fix] Groq rate limit  status=%s quota=%s retry_guidance=%s",
            exc.status_code,
            quota_label or "unspecified",
            wait_message or "unavailable",
        )
        return _fallback(code, message, src_lang, target_lang, is_conv)
    except APITimeoutError:
        return _fallback(code, "Groq request timed out.", src_lang, target_lang, is_conv)
    except APIError as exc:
        return _fallback(code, f"Groq API error: {exc}", src_lang, target_lang, is_conv)
    except Exception as exc:  # noqa: BLE001
        logger.error("[auto_fix] unexpected  error_type=%s", type(exc).__name__)
        return _fallback(code, "Unexpected error during auto-fix.", src_lang, target_lang, is_conv)


def auto_fix_multiple(files: list[dict], model: str = DEFAULT_FIX_MODEL) -> list[dict[str, Any]]:
    results = []
    for f in files:
        r = auto_fix_code(
            code=f["content"], language=f["language"], issues=f.get("issues", []),
            filename=f["path"], source_language=f.get("source_language", ""), model=model,
        )
        results.append({"path": f["path"], "language": f["language"],
                         "original_code": f["content"], "issues": f.get("issues", []), **r})
    return results


# ── Helpers ───────────────────────────────────────────────────────────────────

def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = "\n".join(t.split("\n")[1:])
    if t.endswith("```"):
        t = "\n".join(t.split("\n")[:-1])
    return t.strip()


def _is_python_import_only_region(source: str) -> bool:
    if not source.strip():
        return False
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        return False
    return bool(tree.body) and all(
        isinstance(node, (ast.Import, ast.ImportFrom))
        for node in tree.body
    )


def _is_unused_import_finding(issue: dict[str, Any]) -> bool:
    if not isinstance(issue, dict):
        return False

    identifying_text = (
        issue.get("rule_id"),
        issue.get("rule"),
        issue.get("title"),
    )
    return any(
        re.search(
            r"\b(?:W0611|F401|unused[\s_-]+import|import(?:ed)?[\s_-]+but[\s_-]+unused)\b",
            str(value),
            re.IGNORECASE,
        )
        for value in identifying_text
        if value is not None
    )


def _is_unused_finding(issue: dict[str, Any]) -> bool:
    identifying_text = " ".join(
        str(issue.get(key) or "")
        for key in ("rule_id", "rule", "title")
    )
    return bool(re.search(
        r"\b(?:W0611|W0612|W0614|F401)\b|"
        r"\bunused[\s_-]+(?:variable|import|imported|wildcard)\b",
        identifying_text,
        re.IGNORECASE,
    ))


def static_finding_key(issue: dict[str, Any]) -> tuple[str, str, str, str]:
    title = re.sub(r"^\[[^\]]+\]\s*", "", str(issue.get("title") or "")).strip().casefold()
    detail = (
        " ".join(str(issue.get("description") or "").casefold().split())
        if _is_unused_finding(issue)
        else ""
    )
    return (
        str(issue.get("source") or "").strip().casefold(),
        str(issue.get("category") or "").strip().casefold(),
        title,
        detail,
    )


def compare_static_findings(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> dict[str, int]:
    """Compare actionable static findings, distinguishing individual unused names."""
    baseline = Counter(
        static_finding_key(issue)
        for issue in before
        if isinstance(issue, dict) and issue.get("severity") != "info"
    )
    proposed = Counter(
        static_finding_key(issue)
        for issue in after
        if isinstance(issue, dict) and issue.get("severity") != "info"
    )
    baseline_by_resolution = Counter()
    for (source, _category, title, detail), count in baseline.items():
        baseline_by_resolution[source, title, detail] += count
    proposed_by_resolution = Counter()
    for (source, _category, title, detail), count in proposed.items():
        proposed_by_resolution[source, title, detail] += count
    unresolved_by_resolution = baseline_by_resolution & proposed_by_resolution
    unresolved_unused = sum(
        count
        for (_source, _title, detail), count in unresolved_by_resolution.items()
        if detail
    )
    introduced = proposed - baseline

    return {
        "unresolved_findings": sum(unresolved_by_resolution.values()),
        "introduced_findings": sum(introduced.values()),
        "unresolved_unused_findings": unresolved_unused,
        "introduced_unused_findings": sum(
            count
            for key, count in introduced.items()
            if key[3]
        ),
    }


def unused_static_findings(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        issue for issue in issues
        if isinstance(issue, dict)
        and issue.get("severity") != "info"
        and _is_unused_finding(issue)
    ]


def validation_retry_feedback(issues: list[dict[str, Any]]) -> str:
    unused_findings = unused_static_findings(issues)
    if not unused_findings:
        return ""
    diagnostics = "\n".join(
        f"- {str(issue.get('title') or 'Unused variable/import')[:200]}: "
        f"{str(issue.get('description') or '')[:300]}"
        for issue in unused_findings
    )
    return (
        "The previous proposal was rejected after independent static re-analysis found "
        "unused variables or imports in the proposed source. Remove unused assignments "
        "and imports rather than renaming them or replacing unused credentials with "
        "environment-variable assignments. Preserve the requested fixes and behavior, "
        "and do not introduce new declarations.\n"
        f"New analysis findings:\n{diagnostics}"
    )


def _parse(raw: str, original: str, allow_empty: bool = False) -> dict[str, Any]:
    cleaned = _strip_fences(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        logger.warning("[auto_fix] response was not valid JSON; retaining original code")
        return {
            "fixed_code": original,
            "changes": [],
            "change_count": 0,
            "summary": "No correction was applied because the AI response could not be validated.",
            "ai_available": False,
            "error": "The AI returned an invalid response. The original code was preserved.",
        }

    if not isinstance(data, dict) or not isinstance(data.get("corrected_code"), str):
        logger.warning("[auto_fix] response schema invalid; retaining original code")
        return {
            "fixed_code": original,
            "changes": [],
            "change_count": 0,
            "summary": "No correction was applied because the AI response had an invalid format.",
            "ai_available": False,
            "error": "The AI response did not contain corrected_code. The original code was preserved.",
        }

    code = data["corrected_code"]
    if code.strip().startswith("```") and code.strip().endswith("```"):
        code = "\n".join(code.strip().splitlines()[1:-1])
    if not code.strip() and not allow_empty:
        return {
            "fixed_code": original,
            "changes": [],
            "change_count": 0,
            "summary": "No correction was applied because the proposed code was empty.",
            "ai_available": False,
            "error": "The AI returned empty corrected code. The original code was preserved.",
        }
    code = _preserve_source_formatting(original, code)
    changes = calculate_change_hunks(original, code)
    return {"fixed_code": code, "changes": changes, "change_count": len(changes),
            "summary": str(data.get("summary", ""))[:1000], "ai_available": True,
            "error": None, "proposal_status": "proposed" if code != original else "unchanged"}


def _fallback(code: str, reason: str, src: str, tgt: str, is_conv: bool) -> dict[str, Any]:
    return {"fixed_code": code, "changes": [], "summary": f"Auto-fix unavailable: {reason}",
            "change_count": 0, "ai_available": False, "error": reason,
            "source_language": src, "target_language": tgt, "is_conversion": is_conv,
            "proposal_status": "unavailable"}
