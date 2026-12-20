
import os
import socket
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.github_pr_runner import persist_review_findings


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
            # DNS failure should not raise an exception.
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


if __name__ == "__main__":
    unittest.main()
