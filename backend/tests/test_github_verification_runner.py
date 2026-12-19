import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.github_verification_runner import run_target_tests, run_verification


class GitHubVerificationRunnerTests(unittest.TestCase):
    def _run_tests(self, junit_xml, return_code=0):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)

        def fake_run(command, **_kwargs):
            report_path = Path(command[command.index("--junitxml") + 1])
            if junit_xml is not None:
                report_path.write_text(junit_xml, encoding="utf-8")
            return SimpleNamespace(
                returncode=return_code,
                stdout="untrusted summary: 99 passed",
                stderr="",
            )

        with (
            patch("scripts.github_verification_runner._has_python_tests", return_value=True),
            patch("scripts.github_verification_runner._install_python_dependencies", return_value=""),
            patch("scripts.github_verification_runner.subprocess.run", side_effect=fake_run),
        ):
            result = run_target_tests(root)
        return root, result

    def test_all_skipped_pytest_cases_do_not_pass(self):
        xml = (
            '<testsuites><testsuite tests="2" skipped="2">'
            '<testcase name="first"><skipped /></testcase>'
            '<testcase name="second"><skipped /></testcase>'
            "</testsuite></testsuites>"
        )
        root, result = self._run_tests(xml)

        self.assertEqual(result["test_status"], "skipped")
        self.assertTrue(result["tests_run"])
        self.assertEqual(result["tests_total"], 2)

        with (
            patch("scripts.github_verification_runner._head_sha", return_value="b" * 40),
            patch("scripts.github_verification_runner.apply_candidate_patch"),
            patch(
                "scripts.github_verification_runner.run_target_tests",
                return_value=result,
            ),
        ):
            verification = run_verification(
                root=root,
                candidate_id="candidate-test",
                repository_id="101",
                pull_number=8,
                base_sha="a" * 40,
                head_sha="b" * 40,
                patch_sha256="c" * 64,
                patch_base64="encoded",
            )

        self.assertEqual(verification["conclusion"], "failure")

    def test_success_requires_nonempty_junit_report_with_only_passed_cases(self):
        xml = (
            '<testsuites><testsuite tests="2" failures="0" errors="0" skipped="0">'
            '<testcase name="first" /><testcase name="second" />'
            "</testsuite></testsuites>"
        )
        _, result = self._run_tests(xml)

        self.assertEqual(result["test_status"], "passed")
        self.assertTrue(result["tests_run"])
        self.assertEqual(result["tests_total"], 2)

    def test_empty_or_invalid_junit_report_never_passes(self):
        for report in (None, "<invalid"):
            with self.subTest(report=report):
                _, result = self._run_tests(report)
                self.assertNotEqual(result["test_status"], "passed")

    def test_failed_pytest_exit_never_passes_even_with_clean_report(self):
        xml = (
            '<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0">'
            '<testcase name="first" />'
            "</testsuite></testsuites>"
        )
        _, result = self._run_tests(xml, return_code=1)

        self.assertEqual(result["test_status"], "failed")

    def test_repository_pytest_module_cannot_shadow_trusted_test_runner(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "tests").mkdir()
        (root / "tests" / "test_probe.py").write_text(
            "def test_probe():\n    assert True\n",
            encoding="utf-8",
        )
        (root / "pytest.py").write_text(
            "raise RuntimeError('untrusted pytest module was imported')\n",
            encoding="utf-8",
        )

        with patch(
            "scripts.github_verification_runner._install_python_dependencies",
            return_value="",
        ):
            result = run_target_tests(root)

        self.assertEqual(result["test_status"], "passed", result["test_logs"])


if __name__ == "__main__":
    unittest.main()
