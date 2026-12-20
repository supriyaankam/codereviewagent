
"""GitHub REST API client for CodeGuard AI pull request reviews.

PR source files are retrieved as text. They are never executed.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
MAX_FILE_BYTES = 1_000_000
VERIFICATION_WORKFLOW_FILE = "codeguard-r3-verify.yml"

# Retry settings for GitHub rate limits.
MAX_RATE_LIMIT_RETRIES = 2
DEFAULT_RATE_LIMIT_WAIT = 60
MAX_AUTOMATIC_RATE_LIMIT_WAIT = 120


class GitHubAPIError(RuntimeError):
    """Raised when a GitHub API request fails."""


class GitHubClient:
    def __init__(self, token: str | None = None):
        self.token = token or os.getenv("GITHUB_TOKEN")

        if not self.token:
            raise GitHubAPIError("GITHUB_TOKEN is not configured.")

    def _request(
        self,
        method: str,
        endpoint: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        url = (
            endpoint
            if endpoint.startswith("https://")
            else f"{GITHUB_API_BASE}{endpoint}"
        )

        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "CodeGuard-AI",
        }

        data = None

        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            request = Request(
                url,
                data=data,
                headers=headers,
                method=method.upper(),
            )

            try:
                with urlopen(request, timeout=30) as response:
                    response_data = response.read()

                    if not response_data:
                        return {}

                    return json.loads(response_data.decode("utf-8"))

            except HTTPError as exc:
                # Read GitHub's response body to identify the actual failure.
                try:
                    error_body = exc.read().decode(
                        "utf-8",
                        errors="replace",
                    )
                    error_data = json.loads(error_body)

                    if isinstance(error_data, dict):
                        error_message = error_data.get(
                            "message",
                            "No error message provided by GitHub.",
                        )

                        api_errors = error_data.get("errors")

                        if api_errors:
                            error_details = json.dumps(api_errors)
                            error_message = (
                                f"{error_message} "
                                f"Details: {error_details[:1000]}"
                            )
                    else:
                        error_message = (
                            "GitHub returned an unexpected error."
                        )

                except (
                    json.JSONDecodeError,
                    AttributeError,
                    OSError,
                ):
                    error_message = (
                        "Unable to read GitHub error details."
                    )

                response_headers = exc.headers or {}
                message_lower = error_message.lower()

                remaining = response_headers.get(
                    "X-RateLimit-Remaining"
                )

                is_secondary_limit = (
                    exc.code == 403
                    and "secondary rate limit" in message_lower
                )

                is_primary_limit = (
                    exc.code == 403
                    and "rate limit" in message_lower
                    and remaining == "0"
                )

                is_rate_limited = (
                    is_secondary_limit or is_primary_limit
                )

                if (
                    is_rate_limited
                    and attempt < MAX_RATE_LIMIT_RETRIES
                ):
                    retry_after = response_headers.get("Retry-After")
                    reset_at = response_headers.get(
                        "X-RateLimit-Reset"
                    )

                    delay: int | None = None

                    if retry_after:
                        try:
                            delay = max(0, int(retry_after))
                        except (ValueError, TypeError):
                            delay = None

                    if (
                        delay is None
                        and reset_at
                        and is_primary_limit
                    ):
                        try:
                            delay = max(
                                0,
                                int(reset_at) - int(time.time()),
                            )
                        except (ValueError, TypeError):
                            delay = None

                    if delay is None:
                        delay = (
                            DEFAULT_RATE_LIMIT_WAIT * (attempt + 1)
                        )

                    if delay <= MAX_AUTOMATIC_RATE_LIMIT_WAIT:
                        logger.warning(
                            "GitHub rate limit detected for %s %s. "
                            "Waiting %s seconds before retry "
                            "(attempt %s/%s).",
                            method.upper(),
                            endpoint,
                            delay,
                            attempt + 1,
                            MAX_RATE_LIMIT_RETRIES,
                        )

                        time.sleep(delay)
                        continue

                    logger.error(
                        "GitHub rate limit requires a wait of %s "
                        "seconds. Automatic retry skipped.",
                        delay,
                    )

                request_id = response_headers.get(
                    "X-GitHub-Request-Id",
                    "unavailable",
                )

                logger.error(
                    "GitHub API returned HTTP %s for %s %s. "
                    "Message: %s. Request ID: %s",
                    exc.code,
                    method.upper(),
                    endpoint,
                    error_message,
                    request_id,
                )

                raise GitHubAPIError(
                    f"GitHub API error {exc.code}: {error_message} "
                    f"(Request ID: {request_id})"
                ) from exc

            except (URLError, TimeoutError) as exc:
                logger.error(
                    "GitHub API connection failed: %s",
                    exc,
                )

                raise GitHubAPIError(
                    "Unable to connect to GitHub API."
                ) from exc

            except (
                json.JSONDecodeError,
                UnicodeDecodeError,
            ) as exc:
                logger.error(
                    "GitHub API returned an invalid response for %s",
                    endpoint,
                )

                raise GitHubAPIError(
                    "GitHub API returned an invalid response."
                ) from exc

        raise GitHubAPIError(
            "GitHub API request failed after retry attempts."
        )

    def _get_paginated(
        self,
        endpoint: str,
    ) -> list[dict[str, Any]]:
        """Fetch all pages from a GitHub API endpoint."""

        results: list[dict[str, Any]] = []
        page = 1

        while True:
            separator = "&" if "?" in endpoint else "?"
            url = f"{endpoint}{separator}per_page=100&page={page}"

            data = self._request("GET", url)

            if not isinstance(data, list):
                raise GitHubAPIError(
                    "Expected a paginated list from GitHub."
                )

            results.extend(data)

            if len(data) < 100:
                break

            page += 1

            if page > 30:
                raise GitHubAPIError(
                    "Pull request exceeds the supported pagination limit."
                )

        return results

    def get_pull_request(
        self,
        owner: str,
        repo: str,
        pull_number: int,
    ) -> dict[str, Any]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/pulls/{pull_number}"
        )

        result = self._request("GET", endpoint)

        if not isinstance(result, dict):
            raise GitHubAPIError(
                "Invalid pull request response."
            )

        return result

    def get_repository(
        self,
        owner: str,
        repo: str,
    ) -> dict[str, Any]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
        )

        result = self._request("GET", endpoint)

        if not isinstance(result, dict):
            raise GitHubAPIError("Invalid repository response.")

        return result

    def get_workflow(
        self,
        owner: str,
        repo: str,
        workflow_file: str = VERIFICATION_WORKFLOW_FILE,
    ) -> dict[str, Any]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/actions/workflows/{quote(workflow_file, safe='')}"
        )

        result = self._request("GET", endpoint)

        if not isinstance(result, dict):
            raise GitHubAPIError(
                "Invalid GitHub Actions workflow response."
            )

        return result

    def dispatch_workflow(
        self,
        owner: str,
        repo: str,
        workflow_file: str,
        ref: str,
        inputs: dict[str, str],
    ) -> None:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/actions/workflows/{quote(workflow_file, safe='')}/dispatches"
        )

        self._request(
            "POST",
            endpoint,
            {"ref": ref, "inputs": inputs},
        )

    def get_workflow_run_attempt(
        self,
        owner: str,
        repo: str,
        run_id: int,
        attempt: int,
    ) -> dict[str, Any]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/actions/runs/{run_id}/attempts/{attempt}"
        )

        result = self._request("GET", endpoint)

        if not isinstance(result, dict):
            raise GitHubAPIError(
                "Invalid GitHub Actions run response."
            )

        return result

    def get_workflow_run(
        self,
        owner: str,
        repo: str,
        run_id: int,
    ) -> dict[str, Any]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/actions/runs/{run_id}"
        )

        result = self._request("GET", endpoint)

        if not isinstance(result, dict):
            raise GitHubAPIError(
                "Invalid GitHub Actions run response."
            )

        return result

    def get_pull_request_files(
        self,
        owner: str,
        repo: str,
        pull_number: int,
    ) -> list[dict[str, Any]]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/pulls/{pull_number}/files"
        )

        return self._get_paginated(endpoint)

    def get_file_content(
        self,
        owner: str,
        repo: str,
        path: str,
        ref: str,
    ) -> str | None:
        """Retrieve text content at a specific Git commit."""

        safe_path = quote(path, safe="/")

        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/contents/{safe_path}?ref={quote(ref, safe='')}"
        )

        result = self._request("GET", endpoint)

        if not isinstance(result, dict):
            return None

        if result.get("type") != "file":
            return None

        size = result.get("size", 0)

        if not isinstance(size, int) or size < 0:
            return None

        if size > MAX_FILE_BYTES:
            logger.warning(
                "Skipping oversized PR file: %s",
                path,
            )
            return None

        if result.get("encoding") != "base64":
            return None

        encoded_content = result.get("content", "")

        if not isinstance(encoded_content, str):
            return None

        try:
            decoded = base64.b64decode(
                encoded_content,
                validate=False,
            )

            if len(decoded) > MAX_FILE_BYTES:
                logger.warning(
                    "Skipping oversized decoded file: %s",
                    path,
                )
                return None

            return decoded.decode("utf-8")

        except (ValueError, UnicodeDecodeError):
            logger.warning(
                "Unable to decode text content for %s",
                path,
            )
            return None

    def collect_pull_request_files(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        head_sha: str,
    ) -> list[dict[str, Any]]:
        """Collect changed file metadata and retrieve available text contents."""

        changed_files = self.get_pull_request_files(
            owner,
            repo,
            pull_number,
        )

        collected: list[dict[str, Any]] = []

        for item in changed_files:
            path = item.get("filename")
            status = item.get("status", "modified")

            if not isinstance(path, str) or not path:
                continue

            if status == "removed":
                collected.append({
                    "path": path,
                    "status": status,
                    "patch": item.get("patch"),
                    "content": None,
                })
                continue

            content = None

            try:
                content = self.get_file_content(
                    owner,
                    repo,
                    path,
                    head_sha,
                )

            except GitHubAPIError:
                # A single inaccessible file must not stop the entire review.
                logger.warning(
                    "Unable to retrieve PR file content: %s",
                    path,
                )

            collected.append({
                "path": path,
                "status": status,
                "patch": item.get("patch"),
                "content": content,
            })

            time.sleep(0.05)

        return collected

    def create_pull_request_review(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        commit_id: str,
        comments: list[dict[str, Any]],
        body: str,
    ) -> dict[str, Any]:
        """Publish inline review comments and a review summary."""

        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/pulls/{pull_number}/reviews"
        )

        payload: dict[str, Any] = {
            "commit_id": commit_id,
            "body": body,
            "event": "COMMENT",
        }

        if comments:
            payload["comments"] = comments

        result = self._request(
            "POST",
            endpoint,
            payload,
        )

        if not isinstance(result, dict):
            raise GitHubAPIError(
                "Invalid GitHub pull request review response."
            )

        return result

    def get_pull_request_review_comments(
        self,
        owner: str,
        repo: str,
        pull_number: int,
    ) -> list[dict[str, Any]]:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/pulls/{pull_number}/comments"
        )

        return self._get_paginated(endpoint)

    def delete_pull_request_review(
        self,
        owner: str,
        repo: str,
        pull_number: int,
        review_id: int,
    ) -> None:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/pulls/{pull_number}/reviews/{review_id}"
        )

        self._request("DELETE", endpoint)

    def delete_pull_request_review_comment(
        self,
        owner: str,
        repo: str,
        comment_id: int,
    ) -> None:
        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/pulls/comments/{comment_id}"
        )

        self._request("DELETE", endpoint)

    def create_issue_comment(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        body: str,
    ) -> dict[str, Any]:
        """Publish a normal PR conversation comment."""

        endpoint = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/issues/{issue_number}/comments"
        )

        result = self._request(
            "POST",
            endpoint,
            {"body": body},
        )

        if not isinstance(result, dict):
            raise GitHubAPIError(
                "Invalid GitHub issue comment response."
            )

        return result
