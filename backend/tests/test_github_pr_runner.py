
import os
import socket
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from scripts.github_pr_runner import (
    GitHubAPIError,
    _batch_was_published,
    persist_review_findings,
    publish_pull_request_review,
)


class GitHubPRRunnerIngestionTests(unittest.TestCase):

    def setUp(self):
        self.pull_request = {
            "number": 7,
            "base": {
                "repo": {
                    "id": 12345,
                    "full_name": "owner/repo",
                }
            },
        }

        self.review_result = {
            "persisted_findings": [],
        }

        self.environment = {
            "CODEGUARD_REVIEW_INGEST_URL": (
                "https://example.test/api/internal/github/review-findings"
            ),
            "CODEGUARD_REVIEW_INGEST_SECRET": "test-secret",
            "GITHUB_RUN_ID": "123456",
            "GITHUB_RUN_ATTEMPT": "1",
        }

    def test_dns_failure_does_not_fail_published_review(self):
        with (
            patch.dict(os.environ, self.environment),
            patch(
                "scripts.github_pr_runner.urlopen",
                side_effect=socket.gaierror(
                    "Name or service not known"
                ),
            ),
            self.assertLogs(
                "codeguard.github_runner",
                level="WARNING",
            ) as logs,
        ):
            persist_review_findings(
                self.pull_request,
                "a" * 40,
                self.review_result,
            )

        self.assertTrue(
            any(
                "Skipping dashboard persistence" in message
                for message in logs.output
            )
        )

    def test_http_error_is_still_reported(self):
        error = HTTPError(
            "https://example.test",
            503,
            "Service unavailable",
            {},
            None,
        )

        with (
            patch.dict(os.environ, self.environment),
            patch(
                "scripts.github_pr_runner.urlopen",
                side_effect=error,
            ),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "HTTP 503",
            ):
                persist_review_findings(
                    self.pull_request,
                    "a" * 40,
                    self.review_result,
                )


class GitHubPRRunnerPublishingTests(unittest.TestCase):

    def setUp(self):
        self.comment = {
            "path": "example.py",
            "line": 5,
            "side": "RIGHT",
            "body": "Test finding",
        }

        self.client = Mock()

    def test_batch_was_published(self):
        before = []

        after = [
            {
                "path": "example.py",
                "line": 5,
                "body": "Test finding",
            }
        ]

        self.assertTrue(
            _batch_was_published(
                before,
                after,
                [self.comment],
            )
        )

    def test_batch_not_published(self):
        self.assertFalse(
            _batch_was_published(
                [],
                [],
                [self.comment],
            )
        )

    def test_504_but_published_comments_are_confirmed(self):
        self.client.get_pull_request_review_comments.side_effect = [
            [],
            [
                {
                    "path": "example.py",
                    "line": 5,
                    "body": "Test finding",
                }
            ],
        ]

        self.client.create_pull_request_review.side_effect = (
            GitHubAPIError("GitHub API error 504: Gateway Timeout")
        )

        with self.assertLogs(
            "codeguard.github_runner",
            level="WARNING",
        ):
            result = publish_pull_request_review(
                client=self.client,
                owner="owner",
                repo="repo",
                pull_number=7,
                head_sha="a" * 40,
                comments=[self.comment],
                summary="Test summary",
            )

        self.assertEqual(result, 1)

        # Verify that the review POST was not repeated.
        self.client.create_pull_request_review.assert_called_once()

    def test_504_without_published_comments_fails_safely(self):
        self.client.get_pull_request_review_comments.side_effect = [
            [],
            [],
        ]

        self.client.create_pull_request_review.side_effect = (
            GitHubAPIError("GitHub API error 504: Gateway Timeout")
        )

        with self.assertRaisesRegex(
            RuntimeError,
            "No retry attempted",
        ):
            publish_pull_request_review(
                client=self.client,
                owner="owner",
                repo="repo",
                pull_number=7,
                head_sha="a" * 40,
                comments=[self.comment],
                summary="Test summary",
            )

        self.client.create_pull_request_review.assert_called_once()

    def test_non_504_error_is_not_swallowed(self):
        self.client.get_pull_request_review_comments.return_value = []

        self.client.create_pull_request_review.side_effect = (
            GitHubAPIError("GitHub API error 403: Forbidden")
        )

        with self.assertRaisesRegex(
            GitHubAPIError,
            "403",
        ):
            publish_pull_request_review(
                client=self.client,
                owner="owner",
                repo="repo",
                pull_number=7,
                head_sha="a" * 40,
                comments=[self.comment],
                summary="Test summary",
            )

        self.client.create_pull_request_review.assert_called_once()


if __name__ == "__main__":
    unittest.main()
