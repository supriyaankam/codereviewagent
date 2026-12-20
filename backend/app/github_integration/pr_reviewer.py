
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import PurePosixPath
from typing import Any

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
GITHUB_TIMEOUT = 30
GET_MAX_ATTEMPTS = 3


def _safe_github_error(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"GitHub returned HTTP {exc.code}."
    if isinstance(exc, TimeoutError):
        return "GitHub request timed out."
    if isinstance(exc, urllib.error.URLError):
        return "GitHub connection failed."
    return f"Request failed ({type(exc).__name__})."


def _display_path(path: str) -> str:
    return path.replace("\r", "").replace("\n", "")[:200]


def github_api(
    endpoint: str,
    token: str,
    method: str = "GET",
    payload: dict | None = None,
) -> Any:
    """Make an authenticated GitHub API request with bounded GET retries."""

    url = f"{API_BASE}/{endpoint.lstrip('/')}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None

    method = method.upper()
    max_attempts = GET_MAX_ATTEMPTS if method == "GET" else 1

    for attempt in range(max_attempts):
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

        try:
            with urllib.request.urlopen(
                request,
                timeout=GITHUB_TIMEOUT,
            ) as response:
                raw = response.read()
                return json.loads(raw) if raw else None

        except urllib.error.HTTPError as exc:
            retryable = exc.code in (500, 502, 503, 504)
            safe_error = _safe_github_error(exc)
            exc.close()

            if not retryable or attempt == max_attempts - 1:
                raise

            delay = 2 ** (attempt + 1)

            print(
                f"{safe_error} Retrying GET in {delay} seconds "
                f"(attempt {attempt + 1}/{max_attempts})."
            )

            time.sleep(delay)

        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == max_attempts - 1:
                raise

            delay = 2 ** (attempt + 1)

            print(
                f"{_safe_github_error(exc)} Retrying GET in {delay} seconds "
                f"(attempt {attempt + 1}/{max_attempts})."
            )

            time.sleep(delay)

    raise RuntimeError("GitHub API request failed after retries.")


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


def get_file_content(
    repo: str,
    path: str,
    sha: str,
    token: str,
) -> str:
    """Download a file from the PR head commit."""

    encoded_path = urllib.parse.quote(path, safe="/")
    ref = urllib.parse.quote(sha, safe="")

    result = github_api(
        f"repos/{repo}/contents/{encoded_path}?ref={ref}",
        token,
    )

    if not isinstance(result, dict):
        raise ValueError("GitHub file content response is unavailable.")

    if result.get("encoding") != "base64":
        raise ValueError("GitHub file content uses an unsupported encoding.")

    encoded_content = result.get("content")

    if not isinstance(encoded_content, str):
        raise ValueError("GitHub file content is missing.")

    try:
        # GitHub may return Base64 content with whitespace or line breaks.
        normalized_content = "".join(encoded_content.split())

        content = base64.b64decode(
            normalized_content,
            validate=True,
        )

        return content.decode("utf-8")

    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise ValueError(
            "GitHub file content is not valid UTF-8 base64."
        ) from None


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
    """Safely extract a finding's source line."""

    try:
        line = int(issue.get("line"))
        return line if line > 0 else None

    except (TypeError, ValueError):
        return None


def issue_text(issue: dict) -> str:
    """Format a finding for a GitHub inline comment."""

    severity = str(issue.get("severity", "info")).upper()
    title = str(issue.get("title", "Code quality finding"))

    description = str(
        issue.get("description")
        or issue.get("explanation")
        or "No additional explanation provided."
    )

    recommendation = issue.get("recommendation")

    message = f"**{severity}: {title}**\n\n{description}"

    if recommendation:
        message += f"\n\n**Recommendation:** {recommendation}"

    return message


def review_file(path: str, code: str) -> dict:
    """Run static analysis, optional AI review and quality scoring."""

    language = EXTENSION_LANGUAGES.get(
        PurePosixPath(path).suffix.lower()
    )

    if language not in {"python", "javascript"}:
        raise ValueError(f"Unsupported language: {path}")

    # Static analysis is independent of external AI providers.
    static_result = analyze_code(
        language=language,
        code=code,
    )

    static_issues = static_result.get("issues", [])

    ai_result = {
        "issues": [],
        "summary": "AI review was skipped or unavailable.",
        "ai_available": False,
    }

    # AI is optional. Provider errors must not discard static findings.
    if len(code) <= MAX_CODE_CHARS:

        try:
            candidate = run_ai_review(
                code=code,
                language=language,
                project_name=path,
                static_issues=static_issues,
            )

            if isinstance(candidate, dict):
                if (
                    candidate.get("ai_available") is True
                    and isinstance(candidate.get("issues"), list)
                ):
                    ai_result = candidate

        except Exception as exc:
            print(
                f"AI review unavailable for {_display_path(path)}: "
                f"{_safe_github_error(exc)}"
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

    # Combine findings without losing static-analysis results.
    findings = []
    seen = set()

    for issue in [
        *static_issues,
        *ai_result.get("issues", []),
    ]:

        if not isinstance(issue, dict):
            continue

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
        "score": (
            score_result.get("score")
            if score_result
            else None
        ),
        "ai_summary": ai_result.get("summary", ""),
        "ai_available": ai_result.get("ai_available", False),
        "supported": static_result.get("supported", False),
    }


def build_summary(results: list[dict]) -> str:
    """Build the overall pull request review summary."""

    findings = [
        issue
        for result in results
        for issue in result["findings"]
    ]

    scores = [
        result["score"]
        for result in results
        if isinstance(result.get("score"), (int, float))
    ]

    overall_score = (
        round(sum(scores) / len(scores))
        if scores
        else None
    )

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
        (
            f"**Overall quality score:** {overall_score}/100"
            if overall_score is not None
            else "**Overall quality score:** Unavailable"
        ),
        "",
    ]

    if not findings:
        lines.append(
            "No issues were found in the reviewed files. Great work!"
        )

    else:
        lines.append("### Findings")

        for result in results:

            if not result["findings"]:
                continue

            lines.append(f"\n**{result['path']}**")

            for issue in result["findings"]:
                line = issue_line(issue)
                location = f" (line {line})" if line else ""

                severity = str(
                    issue.get("severity", "info")
                ).upper()

                title = issue.get("title", "Code finding")

                lines.append(
                    f"- **{severity}**{location}: {title}"
                )

    lines.extend([
        "",
        "---",
        "_Automated review by Code Review Agent._",
    ])

    return "\n".join(lines)


def run_pull_request_review() -> None:
    """Review a GitHub pull request and publish one review."""

    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    number = int(os.environ["PR_NUMBER"])

    try:
        pr = github_api(
            f"repos/{repo}/pulls/{number}",
            token,
        )

        if not isinstance(pr, dict):
            raise ValueError("GitHub returned an invalid pull request response.")

        head = pr.get("head")

        if not isinstance(head, dict) or not isinstance(head.get("sha"), str):
            raise ValueError("GitHub pull request head commit is unavailable.")

        head_sha = head["sha"]

        files = get_pr_files(
            repo,
            number,
            token,
        )

    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        TimeoutError,
    ) as exc:
        raise RuntimeError(
            "GitHub pull request data could not be loaded "
            f"({_safe_github_error(exc)})."
        ) from None

    results = []
    inline_comments = []

    for file_info in files:

        if not isinstance(file_info, dict):
            print("Skipping a malformed GitHub changed-file entry.")
            continue

        path = file_info.get("filename")

        if not isinstance(path, str) or not path:
            print("Skipping a changed file with no valid filename.")
            continue

        extension = PurePosixPath(path).suffix.lower()

        if extension not in EXTENSION_LANGUAGES:
            continue

        if file_info.get("status") == "removed":
            continue

        print(f"Reviewing {_display_path(path)}...")

        try:
            code = get_file_content(
                repo,
                path,
                head_sha,
                token,
            )

            result = review_file(path, code)
            results.append(result)

            changed_lines = changed_lines_from_patch(
                file_info.get("patch")
            )

            for issue in result["findings"]:

                line = issue_line(issue)

                # GitHub only accepts inline comments on changed lines.
                if line is None or line not in changed_lines:
                    continue

                inline_comments.append({
                    "path": path,
                    "line": line,
                    "side": "RIGHT",
                    "body": issue_text(issue),
                })

        except Exception as exc:
            print(
                f"Could not review {_display_path(path)}: "
                f"{_safe_github_error(exc)}"
            )

    if not results:
        summary = (
            "## Code Review Agent\n\n"
            "No supported Python or JavaScript files "
            "were available for review."
        )

    else:
        summary = build_summary(results)

    review_payload = {
        "commit_id": head_sha,
        "body": summary,
        "event": "COMMENT",
        "comments": inline_comments[:MAX_INLINE_COMMENTS],
    }

    # POST is intentionally not retried automatically.
    try:
        github_api(
            f"repos/{repo}/pulls/{number}/reviews",
            token,
            method="POST",
            payload=review_payload,
        )

    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        TimeoutError,
    ) as exc:
        raise RuntimeError(
            "GitHub review submission failed "
            f"({_safe_github_error(exc)}); the POST was not retried "
            "to prevent duplicate reviews."
        ) from None

    print(
        f"Review published. Files: {len(results)}, "
        f"inline comments: "
        f"{min(len(inline_comments), MAX_INLINE_COMMENTS)}"
    )


if __name__ == "__main__":
    run_pull_request_review()
