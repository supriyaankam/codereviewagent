"""Build a test-applicable patch and a matching GitHub suggested change."""

from __future__ import annotations

import difflib
import hashlib
import json
import posixpath
from typing import Any


MAX_CANDIDATE_PATCH_BYTES = 40_000


class InvalidSuggestedChange(ValueError):
    """Raised when an auto-fix cannot be represented as one safe PR suggestion."""


def build_suggested_change(
    *,
    path: str,
    source: str,
    fix: dict[str, Any],
    finding_line: int,
    changed_lines: set[int],
) -> tuple[str, dict[str, Any]]:
    normalized_path = path
    path_parts = normalized_path.split("/")
    if (
        not normalized_path
        or "\\" in normalized_path
        or "\x00" in normalized_path
        or any(ord(character) < 32 for character in normalized_path)
        or normalized_path.startswith("/")
        or any(part in {"", ".", ".."} for part in path_parts)
        or posixpath.normpath(normalized_path) != normalized_path
    ):
        raise InvalidSuggestedChange("The finding path is not a safe repository path.")

    original_region = fix.get("original_region")
    replacement_region = fix.get("replacement_region")
    region_start = fix.get("patch_start_line")
    patch_start = fix.get("patch_start")
    patch_end = fix.get("patch_end")
    if (
        not isinstance(original_region, str)
        or not isinstance(replacement_region, str)
        or isinstance(region_start, bool)
        or not isinstance(region_start, int)
        or region_start <= 0
        or isinstance(patch_start, bool)
        or not isinstance(patch_start, int)
        or isinstance(patch_end, bool)
        or not isinstance(patch_end, int)
        or not 0 <= patch_start <= patch_end <= len(source)
        or source[patch_start:patch_end] != original_region
        or patch_start > 0 and source[patch_start - 1] not in "\r\n"
        or region_start != len(source[:patch_start].splitlines()) + 1
        or fix.get("fixed_code")
        != source[:patch_start] + replacement_region + source[patch_end:]
    ):
        raise InvalidSuggestedChange(
            "The auto-fix did not return a replacement mapped to the exact PR source."
        )
    if original_region == replacement_region:
        raise InvalidSuggestedChange("The auto-fix did not change the selected finding.")

    original_lines = original_region.splitlines(keepends=True)
    replacement_lines = replacement_region.splitlines(keepends=True)
    opcodes = [
        opcode
        for opcode in difflib.SequenceMatcher(
            a=original_lines,
            b=replacement_lines,
            autojunk=False,
        ).get_opcodes()
        if opcode[0] != "equal"
    ]
    if len(opcodes) != 1:
        raise InvalidSuggestedChange(
            "The fix must produce one contiguous change to form a GitHub suggestion."
        )

    _, old_start, old_end, new_start, new_end = opcodes[0]
    if old_start == old_end or new_start == new_end:
        raise InvalidSuggestedChange(
            "Pure insertion and deletion fixes cannot be published as suggestions."
        )

    line = region_start + old_start
    end_line = region_start + old_end - 1
    if not line <= finding_line <= end_line:
        raise InvalidSuggestedChange(
            "The generated replacement does not cover the selected finding."
        )
    if any(changed_line not in changed_lines for changed_line in range(line, end_line + 1)):
        raise InvalidSuggestedChange(
            "The replacement includes lines outside the current pull request diff."
        )

    replacement = "".join(replacement_lines[new_start:new_end])
    if any(item.lstrip().startswith("```") for item in replacement.splitlines()):
        raise InvalidSuggestedChange(
            "The replacement contains a Markdown fence and cannot be represented safely."
        )

    patch = json.dumps(
        {
            "version": 1,
            "path": normalized_path,
            "original_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
            "start_line": line,
            "end_line": end_line,
            "replacement": replacement,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    if len(patch.encode("utf-8")) > MAX_CANDIDATE_PATCH_BYTES:
        raise InvalidSuggestedChange("The proposed patch exceeds the supported size.")

    suggestion = {
        "path": normalized_path,
        "start_line": line,
        "line": end_line,
        "replacement": replacement,
    }
    return patch, suggestion


def suggested_change_body(
    candidate_id: str,
    replacement: str,
) -> str:
    rendered = replacement.rstrip("\r\n")
    return (
        "**CodeGuard AI - test-verified fix candidate**\n\n"
        "This suggested change was generated for the selected finding and will only "
        "be published after the repository verification workflow passes.\n\n"
        "```suggestion\n"
        f"{rendered}\n"
        "```\n\n"
        f"<!-- codeguard-candidate:{candidate_id} -->"
    )
