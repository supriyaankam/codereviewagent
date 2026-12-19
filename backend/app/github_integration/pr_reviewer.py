from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import PurePosixPath
from typing import Any

from app.analyzers.language_analyzer import canonical_language
from app.services.ai_reviewer import MAX_CODE_CHARS, run_ai_review
from app.services.code_analyzer import analyze_code
from app.services.quality_score import calculate_quality_score


API_BASE = "https://api.github.com"
EXTENSION_LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
}
MAX_FILES = 100
MAX_INLINE_COMMENTS = 50


def github_api(endpoint: str, token: str, method: str = "GET",
               payload: dict | None = None) -> Any:
    """Make an authenticated GitHub API request."""
    url = f"{API_BASE}/{endpoint.lstrip('/')}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None

    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def get_pr_files(repo: str, number: int, token: str) -> list[dict]:
    """Retrieve changed files from a pull request."""
    files: list[dict] = []

    for page in range(1, 4):
        result = github_api(
            f"repos/{repo}/pulls/{number}/files"
            f"?per_page=100&page={page}",
            token,
        )
        if not isinstance(result, list):
            break

        files.extend(result)

        if len(result) < 100:
            break

    return files[:MAX_FILES]


def get_file_content(repo: str, path: str, sha: str, token: str) -> str:
    """Download a file from the PR head commit."""
    encoded_path = urllib.parse.quote(path, safe="/")
    ref = urllib.parse.quote(sha, safe="")

    result = github_api(
        f"repos/{repo}/contents/{encoded_path}?ref={ref}",
        token,
    )

    if result.get("encoding") != "base64":
        raise ValueError(f"Unsupported file encoding: {path}")

    content = base64.b64decode(result["content"])
    return content.decode("utf-8")


def changed_lines_from_patch(patch: str | None) -> set[int]:
    """Return added/modified line numbers on the new side of a diff."""
    changed: set[int] = set()
    new_line = 0

    if not patch:
        return changed

    for line in patch.splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if match:
                new_line = int(match.group(1))
        elif line.startswith("+++"):
            continue
        elif line.startswith("+"):
            changed.add(new_line)
            new_line += 1
        elif line.startswith("-"):
            continue
        elif line.startswith(" "):
            new_line += 1

    return changed


def issue_line(issue: dict) -> int | None:
    try:
        line = int(issue.get("line"))
        return line if line > 0 else None
    except (TypeError, ValueError):
        return None


def issue_text(issue: dict) -> str:
    severity = str(issue.get("severity", "info")).upper()
    title = str(issue.get("title", "Code quality finding"))
    description = str(issue.get("description", "No additional explanation provided."))
    recommendation = issue.get("recommendation")

    message = f"**{severity}: {title}**\n\n{description}"

    if recommendation:
        message += f"\n\n**Recommendation:** {recommendation}"

    return message


def review_file(path: str, code: str) -> dict:
    """Run existing static analysis, AI review and quality scoring."""
    language = EXTENSION_LANGUAGES.get(PurePosixPath(path).suffix.lower())

    if language not in {"python", "javascript"}:
        raise ValueError(f"Unsupported language: {path}")

    static_result = analyze_code(language=language, code=code)
    static_issues = static_result.get("issues", [])

    ai_result = {
        "issues": [],
        "summary": "AI review was skipped.",
        "ai_available": False,
    }

    if len(code) <= MAX_CODE_CHARS:
        ai_result = run_ai_review(
            code=code,
            language=language,
            project_name=path,
            static_issues=static_issues,
        )

    score_result = None

    if static_result.get("supported", False):
        score_result = calculate_quality_score(
            code=code,
            language=language,
            ai_issues=ai_result.get("issues", []),
            static_issues=static_issues,
            ai_review_validated=ai_result.get("ai_available", False),
        )

    # Combine duplicate findings without losing static findings.
    findings = []
    seen = set()

    for issue in [*static_issues, *ai_result.get("issues", [])]:
        key = (
            issue_line(issue),
            str(issue.get("severity", "")).lower(),
            str(issue.get("title", "")).strip().lower(),
            str(issue.get("description", "")).strip().lower(),
        )

        if key not in seen:
            seen.add(key)
            findings.append(issue)

    return {
        "path": path,
        "language": language,
        "findings": findings,
        "score": score_result.get("score") if score_result else None,
        "ai_summary": ai_result.get("summary", ""),
        "ai_available": ai_result.get("ai_available", False),
        "supported": static_result.get("supported", False),
    }


def build_summary(results: list[dict]) -> str:
    """Build the overall pull request review summary."""
    findings = [issue for result in results for issue in result["findings"]]

    scores = [
        result["score"]
        for result in results
        if isinstance(result.get("score"), (int, float))
    ]

    overall_score = round(sum(scores) / len(scores)) if scores else None

    counts = {
        severity: sum(
            str(issue.get("severity", "")).lower() == severity
            for issue in findings
        )
        for severity in ("critical", "error", "warning", "info")
    }

    lines = [
        "## Code Review Agent – Pull Request Review",
        "",
        f"**Files reviewed:** {len(results)}",
        f"**Total findings:** {len(findings)}",
        f"**Critical:** {counts['critical']} · "
        f"**Errors:** {counts['error']} · "
        f"**Warnings:** {counts['warning']} · "
        f"**Info:** {counts['info']}",
        "",
        f"**Overall quality score:** "
        f"{overall_score}/100" if overall_score is not None
        else "**Overall quality score:** Unavailable",
        "",
    ]

    if not findings:
        lines.append("No issues were found in the reviewed files. Great work!")
    else:
        lines.append("### Findings")
        for result in results:
            if not result["findings"]:
                continue

            lines.append(f"\n**{result['path']}**")
            for issue in result["findings"]:
                line = issue_line(issue)
                location = f" (line {line})" if line else ""
                severity = str(issue.get("severity", "info")).upper()
                title = issue.get("title", "Code finding")
                lines.append(f"- **{severity}**{location}: {title}")

    lines.extend([
        "",
        "---",
        "_Automated review by Code Review Agent._",
    ])

    return "\n".join(lines)


def run_pull_request_review() -> None:
    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    number = int(os.environ["PR_NUMBER"])

    pr = github_api(f"repos/{repo}/pulls/{number}", token)
    head_sha = pr["head"]["sha"]

    files = get_pr_files(repo, number, token)
    results = []
    inline_comments = []

    for file_info in files:
        path = file_info["filename"]
        extension = PurePosixPath(path).suffix.lower()

        if extension not in EXTENSION_LANGUAGES:
            continue

        if file_info.get("status") == "removed":
            continue

        print(f"Reviewing {path}...")

        try:
            code = get_file_content(repo, path, head_sha, token)
            result = review_file(path, code)
            results.append(result)

            changed_lines = changed_lines_from_patch(file_info.get("patch"))

            for issue in result["findings"]:
                line = issue_line(issue)

                # GitHub accepts inline comments only on changed diff lines.
                if line is None or line not in changed_lines:
                    continue

                inline_comments.append({
                    "path": path,
                    "line": line,
                    "side": "RIGHT",
                    "body": issue_text(issue),
                })

        except Exception as exc:
            print(f"Could not review {path}: {type(exc).__name__}: {exc}")

    if not results:
        summary = (
            "## Code Review Agent\n\n"
            "No supported Python or JavaScript files were available for review."
        )
    else:
        summary = build_summary(results)

    review_payload = {
        "commit_id": head_sha,
        "body": summary,
        "event": "COMMENT",
        "comments": inline_comments[:MAX_INLINE_COMMENTS],
    }

    github_api(
        f"repos/{repo}/pulls/{number}/reviews",
        token,
        method="POST",
        payload=review_payload,
    )

    print(
        f"Review published. Files: {len(results)}, "
        f"inline comments: {min(len(inline_comments), MAX_INLINE_COMMENTS)}"
    )


if __name__ == "__main__":
    run_pull_request_review()