"""Utilities for mapping source files and findings to GitHub PR diff lines."""

from __future__ import annotations

from pathlib import PurePosixPath


LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
}


def detect_language_from_path(path: str) -> str | None:
    """Return the analyzer language for a supported source-file extension."""
    suffix = PurePosixPath(path.replace("\\", "/")).suffix.lower()
    return LANGUAGE_BY_EXTENSION.get(suffix)


def parse_changed_lines(patch: str | None) -> set[int]:
    """
    Return new-file line numbers added or modified by a unified diff.

    Removed lines do not have a corresponding new-file line and are excluded.
    Context lines advance both old and new line counters.
    """
    changed: set[int] = set()

    if not patch:
        return changed

    new_line: int | None = None

    for line in patch.splitlines():
        if line.startswith("@@"):
            # Example: @@ -10,4 +10,6 @@
            try:
                header = line.split("@@", 2)[1].strip()
                new_range = next(
                    part for part in header.split()
                    if part.startswith("+")
                )
                new_start = new_range[1:].split(",", 1)[0]
                new_line = int(new_start)
            except (IndexError, StopIteration, ValueError):
                new_line = None
            continue

        if new_line is None:
            continue

        if line.startswith("\\"):
            # Metadata such as: \ No newline at end of file
            continue

        if line.startswith("+"):
            changed.add(new_line)
            new_line += 1
        elif line.startswith("-"):
            # A removed line has no new-file line number.
            continue
        else:
            # Context line.
            new_line += 1

    return changed


def is_changed_line(line_number: int, changed_lines: set[int]) -> bool:
    """Check whether a finding points to a line changed in the PR."""
    return line_number > 0 and line_number in changed_lines
