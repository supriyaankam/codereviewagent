
"""Prepare CodeGuard AI reviews for GitHub pull requests.

Submitted source code is analyzed statically and is never executed.
"""

from __future__ import annotations

import logging
from typing import Any

from app.services.code_analyzer import analyze_code
from app.services.ai_reviewer import run_ai_review
from app.services.quality_score import calculate_project_quality_score
from app.services.github_diff import (
    detect_language_from_path,
    parse_changed_lines,
)

logger = logging.getLogger(__name__)


def _severity(issue: dict[str, Any]) -> str:
    return str(issue.get("severity", "info")).lower()


def _finding_line(issue: dict[str, Any]) -> int:
    try:
        return int(issue.get("line", 0))
    except (TypeError, ValueError):
        return 0


def _comment_body(issue: dict[str, Any], source: str) -> str:
    """Format one finding as a readable GitHub inline comment."""

    severity = _severity(issue).upper()
    title = str(issue.get("title", "Code issue")).strip()

    if source == "AI":
        explanation = str(
            issue.get("explanation", issue.get("description", ""))
        ).strip()
    else:
        explanation = str(issue.get("description", "")).strip()

    recommendation = str(issue.get("recommendation", "")).strip()

    parts = [
        f"**CodeGuard AI — {severity} ({source})**",
        "",
        f"**{title}**",
    ]

    if explanation:
        parts.extend(["", explanation])

    if recommendation:
        parts.extend(["", f"**Recommendation:** {recommendation}"])

    if source == "AI":
        confidence = str(issue.get("confidence", "unknown")).lower()
        parts.extend(["", f"_AI confidence: {confidence}_"])

    return "\n".join(parts)


def _make_inline_comment(
    path: str,
    issue: dict[str, Any],
    source: str,
) -> dict[str, Any]:
    return {
        "path": path,
        "line": _finding_line(issue),
        "side": "RIGHT",
        "body": _comment_body(issue, source),
    }


def review_changed_files(
    files: list[dict[str, Any]],
    project_name: str = "GitHub Pull Request",
) -> dict[str, Any]:
    """
    Analyze changed PR files and prepare inline comments and a quality score.

    Each file must contain:
        path: repository-relative file path
        content: complete new file contents
        patch: GitHub unified diff patch

    Optional:
        status: GitHub file status

    This function does not publish comments to GitHub.
    """

    inline_comments: list[dict[str, Any]] = []
    persisted_findings: list[dict[str, Any]] = []
    score_inputs: list[dict[str, Any]] = []
    file_reports: list[dict[str, Any]] = []

    severity_counts = {
        "critical": 0,
        "error": 0,
        "warning": 0,
        "info": 0,
    }

    totals = {
        "files_received": len(files),
        "files_analyzed": 0,
        "files_skipped": 0,
        "static_findings": 0,
        "ai_findings": 0,
        "inline_comments": 0,
    }

    for file in files:
        path = str(file.get("path", "")).replace("\\", "/")
        content = file.get("content")
        patch = file.get("patch")
        status = str(file.get("status", "modified")).lower()

        if not path or status == "removed" or not isinstance(content, str):
            totals["files_skipped"] += 1
            continue

        language = detect_language_from_path(path)

        if language is None:
            totals["files_skipped"] += 1
            file_reports.append({
                "path": path,
                "status": "skipped",
                "reason": "Unsupported file extension.",
            })
            continue

        try:
            static_result = analyze_code(
                language=language,
                code=content,
            )

            if not static_result.get("supported", False):
                totals["files_skipped"] += 1
                file_reports.append({
                    "path": path,
                    "language": language,
                    "status": "skipped",
                    "reason": static_result.get(
                        "message", "No analyzer is configured."
                    ),
                })
                continue

            static_issues = static_result.get("issues", [])

            ai_result = run_ai_review(
                code=content,
                language=language,
                project_name=project_name,
                static_issues=static_issues,
            )

            ai_issues = ai_result.get("issues", [])
            ai_available = bool(ai_result.get("ai_available", False))

            # Only successful, high-confidence AI findings are accepted.
            accepted_ai_issues = [
                issue
                for issue in ai_issues
                if ai_available
                and str(issue.get("confidence", "")).lower() == "high"
            ]

            # Include complete contents of changed files in quality scoring.
            score_inputs.append({
                "path": path,
                "code": content,
                "language": language,
                "static_issues": static_issues,
                "ai_issues": ai_issues,
                "ai_available": ai_available,
            })

            changed_lines = parse_changed_lines(patch)

            # Count all accepted findings, including unchanged lines.
            for issue in [*static_issues, *accepted_ai_issues]:
                severity = _severity(issue)

                if severity in severity_counts:
                    severity_counts[severity] += 1

            # Static findings are posted only on changed lines.
            for issue in static_issues:
                line_number = _finding_line(issue)

                if line_number in changed_lines and line_number > 0:
                    inline_comments.append(
                        _make_inline_comment(path, issue, "Static")
                    )
                    persisted_findings.append({
                        **issue,
                        "file_path": path,
                        "source": "static",
                    })

            # High-confidence AI findings are posted only on changed lines.
            for issue in accepted_ai_issues:
                line_number = _finding_line(issue)

                if line_number in changed_lines and line_number > 0:
                    inline_comments.append(
                        _make_inline_comment(path, issue, "AI")
                    )
                    persisted_findings.append({
                        **issue,
                        "file_path": path,
                        "source": "ai",
                    })

            totals["files_analyzed"] += 1
            totals["static_findings"] += len(static_issues)
            totals["ai_findings"] += len(accepted_ai_issues)

            file_reports.append({
                "path": path,
                "language": language,
                "status": "analyzed",
                "static_findings": len(static_issues),
                "ai_findings": len(accepted_ai_issues),
                "ai_available": ai_available,
                "changed_lines": sorted(changed_lines),
                "inline_comments": sum(
                    1 for comment in inline_comments
                    if comment["path"] == path
                ),
                "analysis_message": static_result.get("message", ""),
                "ai_summary": ai_result.get("summary", ""),
                "ai_risk": ai_result.get("overall_risk", "info"),
            })

        except Exception:
            logger.exception("PR review failed for file: %s", path)
            totals["files_skipped"] += 1
            file_reports.append({
                "path": path,
                "language": language,
                "status": "error",
                "reason": "An internal analysis error occurred.",
            })

    # Score the complete contents of supported changed files.
    # Inline comments remain restricted to changed diff lines.
    quality_score = (
        calculate_project_quality_score(score_inputs)
        if score_inputs
        else None
    )

    totals["inline_comments"] = len(inline_comments)

    return {
        "project_name": project_name,
        "files": file_reports,
        "inline_comments": inline_comments,
        "persisted_findings": persisted_findings,
        "quality_score": quality_score,
        "totals": totals,
        "severity_counts": severity_counts,
        "summary": {
            "files_analyzed": totals["files_analyzed"],
            "files_skipped": totals["files_skipped"],
            "inline_comments": totals["inline_comments"],
            "quality_score": (
                quality_score.get("score")
                if quality_score is not None
                else None
            ),
            "severity_counts": severity_counts,
            "score_scope": (
                "Complete contents of supported changed files."
            ),
        },
    }
