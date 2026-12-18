
"""Run CodeGuard AI against a GitHub pull request.

PR source files are retrieved as text and analyzed without execution.
Reviews are published in batches to respect GitHub API limits.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any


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

        response = client.create_pull_request_review(
            owner=owner,
            repo=repo,
            pull_number=pull_number,
            commit_id=head_sha,
            comments=batch,
            body=review_body,
        )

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
