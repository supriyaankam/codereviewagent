import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from app.services.github_fix_candidate import (
    InvalidSuggestedChange,
    build_suggested_change,
    suggested_change_body,
)
from scripts.github_verification_runner import (
    VerificationInputError,
    apply_candidate_patch,
    run_target_tests,
)


class GitHubFixCandidateTests(unittest.TestCase):
    def test_builds_a_matching_single_hunk_patch_and_suggestion(self):
        source = "def calculate(value):\n    return value / 0\n"
        original_region = source
        replacement_region = "def calculate(value):\n    return value\n"

        patch, suggestion = build_suggested_change(
            path="src/calculate.py",
            source=source,
            fix={
                "original_region": original_region,
                "replacement_region": replacement_region,
                "patch_start_line": 1,
                "patch_start": 0,
                "patch_end": len(source),
                "fixed_code": replacement_region,
            },
            finding_line=2,
            changed_lines={2},
        )
        document = json.loads(patch)

        self.assertEqual(document["path"], "src/calculate.py")
        self.assertEqual(document["start_line"], 2)
        self.assertEqual(document["end_line"], 2)
        self.assertEqual(document["replacement"], "    return value\n")
        self.assertEqual(suggestion["line"], 2)
        self.assertIn("```suggestion", suggested_change_body("candidate-x", suggestion["replacement"]))
        self.assertIn("<!-- codeguard-candidate:candidate-x -->", suggested_change_body(
            "candidate-x",
            suggestion["replacement"],
        ))

    def test_rejects_non_diff_lines_multiple_hunks_and_unsafe_paths(self):
        fix = {
            "original_region": "first = 1\nsecond = 2\nthird = 3\n",
            "replacement_region": "first = 4\nsecond = 2\nthird = 5\n",
            "patch_start_line": 1,
        }
        with self.assertRaises(InvalidSuggestedChange):
            build_suggested_change(
                path="src/sample.py",
                source=fix["original_region"],
                fix=fix,
                finding_line=1,
                changed_lines={1, 3},
            )
        with self.assertRaises(InvalidSuggestedChange):
            build_suggested_change(
                path="../outside.py",
                source=fix["original_region"],
                fix=fix,
                finding_line=1,
                changed_lines={1, 2, 3},
            )

    def test_applies_candidate_patch_only_to_exact_checked_out_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "src" / "sample.py"
            target.parent.mkdir()
            source = "value = 1\n"
            target.write_bytes(source.encode("utf-8"))
            patch = json.dumps(
                {
                    "version": 1,
                    "path": "src/sample.py",
                    "original_sha256": hashlib.sha256(source.encode()).hexdigest(),
                    "start_line": 1,
                    "end_line": 1,
                    "replacement": "value = 2\n",
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            encoded = base64.b64encode(patch).decode("ascii")
            digest = hashlib.sha256(patch).hexdigest()

            apply_candidate_patch(root, encoded, digest)

            self.assertEqual(target.read_text(encoding="utf-8"), "value = 2\n")
            with self.assertRaises(VerificationInputError):
                apply_candidate_patch(root, encoded, "0" * 64)

    def test_test_runner_executes_target_tests_without_workflow_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_environment.py").write_text(
                "import os\n"
                "def test_credentials_are_not_inherited():\n"
                "    assert 'GITHUB_TOKEN' not in os.environ\n"
                "    assert 'CODEGUARD_VERIFICATION_SECRET' not in os.environ\n",
                encoding="utf-8",
            )

            result = run_target_tests(root, timeout_seconds=30)

        self.assertEqual(result["test_status"], "passed")
        self.assertTrue(result["tests_run"])
        self.assertEqual(result["tests_total"], 1)


if __name__ == "__main__":
    unittest.main()
