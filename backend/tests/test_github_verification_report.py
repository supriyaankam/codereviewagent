import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.report_github_verification import (
    build_signed_result,
    submit_result,
)


_CANDIDATE_ID = "candidate-" + "a" * 32


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return json.dumps({"candidate_id": _CANDIDATE_ID}).encode()


def _event(conclusion="success", attempt=1):
    return {
        "workflow_run": {
            "id": 789,
            "run_attempt": attempt,
            "conclusion": conclusion,
            "display_title": f"CodeGuard verification: {_CANDIDATE_ID}",
        },
    }


def _artifact(**overrides):
    return {
        "candidate_id": _CANDIDATE_ID,
        "repository_id": "101",
        "pull_number": 8,
        "base_sha": "a" * 40,
        "head_sha": "b" * 40,
        "patch_sha256": "c" * 64,
        "test_status": "failed",
        "tests_run": False,
        "tests_total": 0,
        "test_logs": "untrusted diagnostic output",
        **overrides,
    }


class GitHubVerificationReportTests(unittest.TestCase):
    def test_workflow_conclusion_is_authoritative_over_artifact_test_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            result_path = Path(temporary) / "result.json"
            result_path.write_text(json.dumps(_artifact()), encoding="utf-8")

            candidate_id, result = build_signed_result(_event("success", 2), result_path)

        self.assertEqual(candidate_id, _CANDIDATE_ID)
        self.assertEqual(result["workflow_run_id"], 789)
        self.assertEqual(result["workflow_attempt"], 2)
        self.assertEqual(result["conclusion"], "success")
        self.assertTrue(result["artifact_valid"])
        self.assertEqual(result["test_status"], "passed")
        self.assertFalse(result["tests_run"])
        self.assertEqual(result["tests_total"], 0)

    def test_forged_passing_artifact_cannot_override_failed_workflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            result_path = Path(temporary) / "result.json"
            result_path.write_text(
                json.dumps(_artifact(
                    test_status="passed",
                    tests_run=True,
                    tests_total=4,
                    test_logs="4 passed",
                )),
                encoding="utf-8",
            )

            _, result = build_signed_result(_event("failure"), result_path)

        self.assertTrue(result["artifact_valid"])
        self.assertEqual(result["conclusion"], "failure")
        self.assertEqual(result["test_status"], "failed")

    def test_missing_and_invalid_artifacts_cannot_pass_successful_workflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            missing_path = temporary_path / "missing.json"
            malformed_path = temporary_path / "malformed.json"
            malformed_path.write_text("{", encoding="utf-8")
            invalid_identity_path = temporary_path / "invalid-identity.json"
            invalid_identity_path.write_text(
                json.dumps(_artifact(candidate_id="another-candidate")),
                encoding="utf-8",
            )
            oversized_path = temporary_path / "oversized.json"
            oversized_path.write_text(" " * 64_001, encoding="utf-8")

            for result_path in (
                missing_path,
                malformed_path,
                invalid_identity_path,
                oversized_path,
            ):
                with self.subTest(path=result_path.name):
                    _, result = build_signed_result(_event("success"), result_path)
                    self.assertFalse(result["artifact_valid"])
                    self.assertEqual(result["test_status"], "missing")

    def test_artifact_counts_and_logs_are_bounded_diagnostics(self):
        secret = "ghp_" + "x" * 24
        with tempfile.TemporaryDirectory() as temporary:
            result_path = Path(temporary) / "result.json"
            result_path.write_text(
                json.dumps(_artifact(
                    tests_run=False,
                    tests_total=10**30,
                    test_logs=f"{secret}\n" + ("diagnostic\n" * 3000),
                )),
                encoding="utf-8",
            )

            _, result = build_signed_result(_event("success"), result_path)

        self.assertTrue(result["artifact_valid"])
        self.assertFalse(result["tests_run"])
        self.assertEqual(result["tests_total"], 1_000_000)
        self.assertLessEqual(len(result["test_logs"]), 16_000)
        self.assertNotIn(secret, result["test_logs"])
        self.assertIn("[REDACTED]", result["test_logs"])

    def test_missing_result_on_cancelled_run_is_reported_as_cancelled(self):
        with tempfile.TemporaryDirectory() as temporary:
            candidate_id, result = build_signed_result(
                _event("cancelled"),
                Path(temporary) / "missing.json",
            )

        self.assertEqual(candidate_id, _CANDIDATE_ID)
        self.assertFalse(result["artifact_valid"])
        self.assertEqual(result["test_status"], "cancelled")
        self.assertFalse(result["tests_run"])

    def test_result_submission_requires_https_and_does_not_follow_redirects(self):
        result = {
            "candidate_id": _CANDIDATE_ID,
            "workflow_run_id": 789,
            "workflow_attempt": 1,
        }
        with self.assertRaises(ValueError):
            submit_result(
                result["candidate_id"],
                result,
                "http://example.test/api",
                "signing-key",
            )

        opener = type(
            "Opener",
            (),
            {"open": lambda *_args, **_kwargs: _Response()},
        )()
        with patch(
            "scripts.report_github_verification.build_opener",
            return_value=opener,
        ) as build_opener:
            submit_result(
                result["candidate_id"],
                result,
                "https://backend.example/api/github/verification/candidates",
                "signing-key",
            )

        handler = build_opener.call_args.args[0]
        self.assertEqual(handler.__name__, "_RejectRedirects")


if __name__ == "__main__":
    unittest.main()
