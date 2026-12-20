import io
import os
import unittest
import urllib.error
from unittest.mock import Mock, patch

from app.github_integration.pr_reviewer import (
    MAX_INLINE_COMMENTS,
    get_file_content,
    get_pr_files,
    github_api,
    review_file,
    run_pull_request_review,
)


class GitHubPRReviewerTests(unittest.TestCase):
    def test_get_retries_transient_gateway_errors_without_logging_credentials(self):
        for status in (502, 503, 504):
            with self.subTest(status=status):
                error = urllib.error.HTTPError(
                    "https://api.github.test",
                    status,
                    "synthetic token must not be logged",
                    {},
                    io.BytesIO(b"synthetic-token"),
                )
                response = Mock()
                response.read.return_value = b'{"ok": true}'
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)

                with (
                    patch(
                        "app.github_integration.pr_reviewer.urllib.request.urlopen",
                        side_effect=[error, response],
                    ) as urlopen,
                    patch("app.github_integration.pr_reviewer.time.sleep"),
                    self.assertNoLogs(
                        "app.github_integration.pr_reviewer",
                        level="WARNING",
                    ),
                    patch("builtins.print") as print_output,
                ):
                    result = github_api("repos/example/project", "test-token")

                self.assertEqual(result, {"ok": True})
                self.assertEqual(urlopen.call_count, 2)
                self.assertNotIn(
                    "test-token",
                    " ".join(str(call) for call in print_output.call_args_list),
                )

    def test_post_is_not_retried_after_transient_http_error(self):
        error = urllib.error.HTTPError(
            "https://api.github.test",
            503,
            "synthetic body",
            {},
            io.BytesIO(b"synthetic body"),
        )
        with patch(
            "app.github_integration.pr_reviewer.urllib.request.urlopen",
            side_effect=error,
        ) as urlopen:
            with self.assertRaises(urllib.error.HTTPError):
                github_api(
                    "repos/example/project/pulls/1/reviews",
                    "test-token",
                    method="POST",
                    payload={"event": "COMMENT"},
                )

        self.assertEqual(urlopen.call_count, 1)

    def test_invalid_file_content_is_reported_without_echoing_response_data(self):
        with patch(
            "app.github_integration.pr_reviewer.github_api",
            return_value={"encoding": "base64", "content": "not-base64-secret"},
        ):
            with self.assertRaisesRegex(ValueError, "not valid UTF-8 base64"):
                get_file_content("owner/repo", "src/file.py", "head-sha", "token")

    def test_ai_failure_keeps_static_findings_and_sanitizes_error(self):
        static_issue = {
            "title": "Static finding",
            "description": "A confirmed static finding.",
            "severity": "warning",
            "line": 1,
        }
        with (
            patch(
                "app.github_integration.pr_reviewer.analyze_code",
                return_value={"supported": True, "issues": [static_issue]},
            ),
            patch(
                "app.github_integration.pr_reviewer.run_ai_review",
                side_effect=RuntimeError("sk_test-secret-provider-response"),
            ),
            patch(
                "app.github_integration.pr_reviewer.calculate_quality_score",
                return_value={"score": 80},
            ),
            patch("builtins.print") as print_output,
        ):
            result = review_file("src/example.py", "print('hello')\n")

        self.assertEqual(result["findings"], [static_issue])
        self.assertFalse(result["ai_available"])
        self.assertNotIn(
            "sk_test-secret-provider-response",
            " ".join(str(call) for call in print_output.call_args_list),
        )

    def test_inaccessible_pr_file_does_not_prevent_summary_review(self):
        content_error = urllib.error.HTTPError(
            "https://api.github.test",
            404,
            "synthetic private response",
            {},
            io.BytesIO(b"synthetic-private-response"),
        )
        recorded_reviews = []

        def fake_github_api(endpoint, _token, method="GET", payload=None):
            if endpoint.endswith("/pulls/7"):
                return {"head": {"sha": "head-sha"}}
            if "/pulls/7/files" in endpoint:
                return [
                    None,
                    {
                        "filename": "src/example.py",
                        "status": "modified",
                        "patch": "@@ -0,0 +1 @@\n+print('hello')",
                    },
                ]
            if "/contents/" in endpoint:
                raise content_error
            if endpoint.endswith("/pulls/7/reviews") and method == "POST":
                recorded_reviews.append(payload)
                return {}
            self.fail(f"Unexpected GitHub endpoint: {endpoint}")

        with (
            patch.dict(os.environ, {
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "PR_NUMBER": "7",
            }),
            patch(
                "app.github_integration.pr_reviewer.github_api",
                side_effect=fake_github_api,
            ),
            patch("builtins.print") as print_output,
        ):
            run_pull_request_review()

        self.assertEqual(len(recorded_reviews), 1)
        self.assertEqual(recorded_reviews[0]["commit_id"], "head-sha")
        self.assertIn("No supported Python or JavaScript files", recorded_reviews[0]["body"])
        output = " ".join(str(call) for call in print_output.call_args_list)
        self.assertIn("HTTP 404", output)
        self.assertNotIn("synthetic-private-response", output)

    def test_file_and_inline_comment_limits_are_enforced(self):
        oversized_file_list = [{"filename": f"src/{index}.py"} for index in range(101)]
        with patch(
            "app.github_integration.pr_reviewer.github_api",
            return_value=oversized_file_list,
        ):
            self.assertEqual(len(get_pr_files("owner/repo", 7, "token")), 100)

        files = [
            {
                "filename": f"src/{index}.py",
                "status": "modified",
                "patch": "@@ -0,0 +1 @@\n+print('hello')",
            }
            for index in range(MAX_INLINE_COMMENTS + 1)
        ]
        review_payloads = []

        def fake_github_api(endpoint, _token, method="GET", payload=None):
            if endpoint.endswith("/pulls/7"):
                return {"head": {"sha": "head-sha"}}
            if "/pulls/7/files" in endpoint:
                return files
            if endpoint.endswith("/pulls/7/reviews") and method == "POST":
                review_payloads.append(payload)
                return {}
            self.fail(f"Unexpected GitHub endpoint: {endpoint}")

        finding = {
            "line": 1,
            "severity": "warning",
            "title": "Finding",
            "description": "A test finding.",
        }
        with (
            patch.dict(os.environ, {
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "PR_NUMBER": "7",
            }),
            patch(
                "app.github_integration.pr_reviewer.github_api",
                side_effect=fake_github_api,
            ),
            patch(
                "app.github_integration.pr_reviewer.get_file_content",
                return_value="print('hello')\n",
            ),
            patch(
                "app.github_integration.pr_reviewer.review_file",
                return_value={
                    "path": "src/example.py",
                    "language": "python",
                    "findings": [finding],
                    "score": 80,
                    "ai_available": False,
                },
            ),
            patch("builtins.print"),
        ):
            run_pull_request_review()

        self.assertEqual(len(review_payloads), 1)
        self.assertEqual(len(review_payloads[0]["comments"]), MAX_INLINE_COMMENTS)


if __name__ == "__main__":
    unittest.main()
