
"""Run CodeGuard AI against a GitHub pull request.

PR source files are retrieved as text and analyzed without execution.
Reviews are published in batches to respect GitHub API limits.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen


# Ensure the backend directory is available for app imports.
BACKEND_DIR = Path(__file__).resolve().parents[1]

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


from app.services.github_api import GitHubAPIError, GitHubClient
from app.services.github_pr_review import review_changed_files


logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger("codeguard.github_runner")

# GitHub accepts at most 100 inline comments in one pull request review.
MAX_COMMENTS_PER_REVIEW = 100


def get_required_environment(name: str) -> str:
    """Read a required environment variable."""
    value = os.getenv(name, "").strip()

    if not value:
        raise RuntimeError(
            f"Required environment variable {name} is missing."
        )

    return value


def split_comment_batches(
    comments: list[dict[str, Any]],
    batch_size: int = MAX_COMMENTS_PER_REVIEW,
) -> list[list[dict[str, Any]]]:
    """Split inline comments into batches within the GitHub API limit."""

    if batch_size <= 0:
        raise ValueError("batch_size must be positive.")

    return [
        comments[index:index + batch_size]
        for index in range(0, len(comments), batch_size)
    ]


def _comment_identity(
    comment: dict[str, Any],
) -> tuple[str, int, str]:
    """Return stable fields identifying a GitHub inline comment."""

    line = comment.get("line") or comment.get("original_line") or 0

    try:
        line_number = int(line)
    except (TypeError, ValueError):
        line_number = 0

    return (
        str(comment.get("path", "")),
        line_number,
        str(comment.get("body", "")).strip(),
    )


def _batch_was_published(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    batch: list[dict[str, Any]],
) -> bool:
    """Check whether every comment in a batch appeared after submission."""

    before_counts = Counter(
        _comment_identity(comment) for comment in before
    )
    after_counts = Counter(
        _comment_identity(comment) for comment in after
    )
    expected_counts = Counter(
        _comment_identity(comment) for comment in batch
    )

    new_counts = after_counts - before_counts

    return all(
        new_counts[identity] >= count
        for identity, count in expected_counts.items()
    )


def build_pr_summary(
    pull_request: dict[str, Any],
    review_result: dict[str, Any],
) -> str:
    """Build the summary comment posted to the pull request."""

    number = pull_request.get("number", "unknown")
    title = str(pull_request.get("title", "Pull Request"))

    summary = review_result.get("summary", {})
    totals = review_result.get("totals", {})
    severity = review_result.get("severity_counts", {})

    score = summary.get("quality_score")

    if score is None:
        score_text = "Unavailable"
    else:
        score_text = f"**{score}/100**"

    lines = [
        "## CodeGuard AI - Pull Request Review",
        "",
        f"**PR:** #{number} - {title}",
        "",
        "### Quality Score",
        "",
        score_text,
        "",
        "### Review Statistics",
        "",
        f"- Files received: {totals.get('files_received', 0)}",
        f"- Files analyzed: {totals.get('files_analyzed', 0)}",
        f"- Files skipped: {totals.get('files_skipped', 0)}",
        f"- Static findings: {totals.get('static_findings', 0)}",
        f"- Accepted AI findings: {totals.get('ai_findings', 0)}",
        f"- Inline comments: {totals.get('inline_comments', 0)}",
        "",
        "### Severity Breakdown",
        "",
        f"- Critical: {severity.get('critical', 0)}",
        f"- Error: {severity.get('error', 0)}",
        f"- Warning: {severity.get('warning', 0)}",
        f"- Info: {severity.get('info', 0)}",
        "",
        "### File Analysis",
        "",
    ]

    for file_report in review_result.get("files", []):
        path = file_report.get("path", "Unknown file")
        status = file_report.get("status", "unknown")

        lines.append(f"- `{path}` - {status}")

        if file_report.get("reason"):
            lines.append(f"  - Reason: {file_report['reason']}")

        if file_report.get("analysis_message"):
            lines.append(
                f"  - Analysis: {file_report['analysis_message']}"
            )

    lines.extend([
        "",
        "### Score Scope",
        "",
        "The quality score is calculated from the complete contents "
        "of supported changed files, not only the added lines.",
        "",
        "Inline comments are restricted to findings mapped to changed "
        "lines in the pull request diff.",
        "",
        "### Analysis Safety",
        "",
        "Submitted source code was analyzed as text and was never executed.",
        "",
        "---",
        "_Generated automatically by CodeGuard AI._",
    ])

    return "\n".join(lines)


def publish_pull_request_review(
    client: GitHubClient,
    owner: str,
    repo: str,
    pull_number: int,
    head_sha: str,
    comments: list[dict[str, Any]],
    summary: str,
) -> int:
    """Publish all inline comments in batches and include one summary."""

    batches = split_comment_batches(comments)

    if not batches:
        logger.info(
            "No inline findings. Publishing summary comment only."
        )

        response = client.create_issue_comment(
            owner=owner,
            repo=repo,
            issue_number=pull_number,
            body=summary,
        )

        if not isinstance(response, dict):
            raise GitHubAPIError(
                "GitHub returned an invalid summary comment response."
            )

        logger.info(
            "PR summary comment published. Comment ID: %s",
            response.get("id", "unknown"),
        )

        return 0

    total_published = 0

    for batch_index, batch in enumerate(batches):
        # Include the summary in the first review only.
        review_body = (
            summary
            if batch_index == 0
            else "Additional CodeGuard AI inline findings."
        )

        logger.info(
            "Publishing review batch %s/%s with %s comments.",
            batch_index + 1,
            len(batches),
            len(batch),
        )

        # Take a snapshot before submitting the review.
        # This lets us distinguish newly published comments
        # from comments that already existed on the PR.
        try:
            comments_before = client.get_pull_request_review_comments(
                owner=owner,
                repo=repo,
                pull_number=pull_number,
            )

        except GitHubAPIError as exc:
            logger.warning(
                "Could not snapshot existing PR comments: %s",
                exc,
            )
            comments_before = None

        try:
            response = client.create_pull_request_review(
                owner=owner,
                repo=repo,
                pull_number=pull_number,
                commit_id=head_sha,
                comments=batch,
                body=review_body,
            )

        except GitHubAPIError as exc:
            # Only handle HTTP 504 specially.
            # Other GitHub API errors must propagate normally.
            if "504" not in str(exc):
                raise

            logger.warning(
                "GitHub returned HTTP 504. Checking whether batch %s "
                "was already published.",
                batch_index + 1,
            )

            # Without a baseline snapshot, we cannot safely determine
            # whether these comments were newly published.
            if comments_before is None:
                raise RuntimeError(
                    "GitHub review returned HTTP 504 and existing "
                    "comments could not be checked. No retry attempted."
                ) from exc

            # Check GitHub again to verify publication.
            try:
                comments_after = client.get_pull_request_review_comments(
                    owner=owner,
                    repo=repo,
                    pull_number=pull_number,
                )

            except GitHubAPIError as verify_error:
                raise RuntimeError(
                    "GitHub review returned HTTP 504 and publication "
                    "could not be verified. No retry attempted."
                ) from verify_error

            # Count comments added after the original snapshot.
            if not _batch_was_published(
                comments_before,
                comments_after,
                batch,
            ):
                raise RuntimeError(
                    "GitHub review returned HTTP 504, and all expected "
                    "comments could not be confirmed. No retry attempted."
                ) from exc

            logger.warning(
                "Confirmed that GitHub published review batch %s "
                "despite the HTTP 504 response.",
                batch_index + 1,
            )

            # Treat the confirmed publication as successful.
            response = {
                "id": "confirmed-after-timeout",
            }

        if not isinstance(response, dict):
            raise GitHubAPIError(
                "GitHub returned an invalid pull request review response."
            )

        total_published += len(batch)

        logger.info(
            "Review batch %s published. Review ID: %s",
            batch_index + 1,
            response.get("id", "unknown"),
        )

    return total_published


def persist_review_findings(
    pull_request: dict[str, Any],
    head_sha: str,
    review_result: dict[str, Any],
) -> None:
    """Send persisted inline findings to the authenticated backend endpoint."""

    endpoint = os.getenv("CODEGUARD_REVIEW_INGEST_URL", "").strip()
    secret = os.getenv("CODEGUARD_REVIEW_INGEST_SECRET", "").strip()

    if not endpoint and not secret:
        logger.info(
            "Repository dashboard ingestion is not configured; "
            "findings were not persisted."
        )
        return

    if not endpoint or not secret:
        raise RuntimeError(
            "Both CODEGUARD_REVIEW_INGEST_URL and "
            "CODEGUARD_REVIEW_INGEST_SECRET are required."
        )

    repository = pull_request.get("base", {}).get("repo", {})
    repository_id = repository.get("id")
    full_name = repository.get("full_name")
    pull_number = pull_request.get("number")

    run_id = os.getenv("GITHUB_RUN_ID", "").strip()
    run_attempt = os.getenv("GITHUB_RUN_ATTEMPT", "1").strip()

    if not isinstance(repository_id, (int, str)):
        raise RuntimeError(
            "GitHub did not provide repository identity for finding persistence."
        )

    if not isinstance(full_name, str):
        raise RuntimeError(
            "GitHub did not provide repository identity for finding persistence."
        )

    if (
        isinstance(pull_number, bool)
        or not isinstance(pull_number, int)
        or pull_number <= 0
    ):
        raise RuntimeError(
            "GitHub did not provide a valid pull request number."
        )

    if not run_id or not run_attempt.isdigit():
        raise RuntimeError(
            "GitHub workflow run identity is unavailable for finding persistence."
        )

    payload = {
        "repository_id": str(repository_id),
        "full_name": full_name,
        "review_id": f"{run_id}:{run_attempt}",
        "pull_number": pull_number,
        "head_sha": head_sha,
        "reviewed_at": (
            datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        ),
        "findings": review_result.get("persisted_findings", []),
    }

    body = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")

    signature = hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()

    request = Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-CodeGuard-Signature": f"sha256={signature}",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=30) as response:
            response_body = response.read()

    except HTTPError as exc:
        logger.error(
            "Review-finding ingestion returned HTTP %s.",
            exc.code,
        )
        raise RuntimeError(
            f"Review-finding ingestion failed with HTTP {exc.code}."
        ) from exc

    except OSError:
        # Includes socket.gaierror (DNS failure), connection errors,
        # and socket-level timeout/network failures.
        logger.warning(
            "Review-finding ingestion could not reach the backend. "
            "Skipping dashboard persistence; "
            "GitHub review was already published."
        )
        return

    try:
        result = json.loads(response_body.decode("utf-8"))

    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError(
            "Review-finding ingestion returned an invalid response."
        ) from exc

    if (
        not isinstance(result, dict)
        or isinstance(result.get("stored_findings"), bool)
        or not isinstance(result.get("stored_findings"), int)
    ):
        raise RuntimeError(
            "Review-finding ingestion returned an invalid response."
        )

    logger.info(
        "Persisted %s PR findings for repository ID %s.",
        result["stored_findings"],
        repository_id,
    )


def run_pull_request_review() -> None:
    """Fetch, analyze, and publish a GitHub pull request review."""

    repository = get_required_environment("GITHUB_REPOSITORY")
    pull_number_text = get_required_environment("PR_NUMBER")

    try:
        pull_number = int(pull_number_text)

    except ValueError as exc:
        raise RuntimeError(
            "PR_NUMBER must be an integer."
        ) from exc

    if pull_number <= 0:
        raise RuntimeError("PR_NUMBER must be positive.")

    if repository.count("/") != 1:
        raise RuntimeError(
            "GITHUB_REPOSITORY must have the owner/repository format."
        )

    owner, repo = repository.split("/", 1)

    if not owner or not repo:
        raise RuntimeError(
            "GITHUB_REPOSITORY must contain a valid owner and repository."
        )

    logger.info(
        "Starting CodeGuard review for %s PR #%s",
        repository,
        pull_number,
    )

    client = GitHubClient()

    pull_request = client.get_pull_request(
        owner,
        repo,
        pull_number,
    )

    if pull_request.get("state") != "open":
        logger.info("Pull request is not open. Skipping review.")
        return

    head = pull_request.get("head", {})
    head_sha = head.get("sha")

    if not isinstance(head_sha, str) or not head_sha.strip():
        raise RuntimeError(
            "GitHub did not provide a valid PR head commit SHA."
        )

    project_name = str(
        pull_request.get("title", f"{repo} PR #{pull_number}")
    )

    files = client.collect_pull_request_files(
        owner=owner,
        repo=repo,
        pull_number=pull_number,
        head_sha=head_sha,
    )

    logger.info("Retrieved %s changed files.", len(files))

    review_result = review_changed_files(
        files=files,
        project_name=project_name,
    )

    summary = build_pr_summary(
        pull_request,
        review_result,
    )

    comments = review_result.get("inline_comments", [])

    published_comments = publish_pull_request_review(
        client=client,
        owner=owner,
        repo=repo,
        pull_number=pull_number,
        head_sha=head_sha,
        comments=comments,
        summary=summary,
    )

    persist_review_findings(
        pull_request=pull_request,
        head_sha=head_sha,
        review_result=review_result,
    )

    logger.info(
        "Review completed. Files analyzed: %s, "
        "inline comments published: %s, quality score: %s",
        review_result["totals"]["files_analyzed"],
        published_comments,
        review_result["summary"]["quality_score"],
    )


if __name__ == "__main__":
    try:
        run_pull_request_review()

    except GitHubAPIError:
        logger.exception("GitHub API operation failed.")
        sys.exit(1)

    except Exception:
        logger.exception("CodeGuard PR review failed.")
        sys.exit(1)
