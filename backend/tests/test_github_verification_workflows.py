import unittest
from pathlib import Path

import yaml


WORKSPACE = Path(__file__).resolve().parents[2]
WORKFLOWS = WORKSPACE / ".github" / "workflows"


class GitHubVerificationWorkflowTests(unittest.TestCase):
    def load_workflow(self, name):
        return yaml.load(
            (WORKFLOWS / name).read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )

    def test_verifier_uses_exact_pr_head_and_has_no_privileged_secrets(self):
        workflow = self.load_workflow("codeguard-r3-verify.yml")
        verifier = workflow["jobs"]["verify"]
        source = (WORKFLOWS / "codeguard-r3-verify.yml").read_text(encoding="utf-8")
        checkouts = [
            step for step in verifier["steps"]
            if step.get("uses", "").startswith("actions/checkout@")
        ]

        self.assertIn("workflow_dispatch", workflow["on"])
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(
            [step["with"]["ref"] for step in checkouts],
            [
                "${{ github.workflow_sha }}",
                "refs/pull/${{ inputs.pull_number }}/head",
            ],
        )
        self.assertTrue(all(step["with"]["persist-credentials"] == "false" for step in checkouts))
        self.assertNotIn("pull_request_target", workflow["on"])
        self.assertNotIn("${{ secrets.", source)
        self.assertIn("github_verification_runner.py", source)

    def test_privileged_result_reporter_is_separate_and_only_receives_hmac_secret(self):
        workflow = self.load_workflow("codeguard-r3-report.yml")
        reporter = workflow["jobs"]["report"]
        source = (WORKFLOWS / "codeguard-r3-report.yml").read_text(encoding="utf-8")
        checkout = next(
            step for step in reporter["steps"]
            if step.get("uses", "").startswith("actions/checkout@")
        )

        self.assertIn("workflow_run", workflow["on"])
        self.assertEqual(workflow["permissions"], {
            "actions": "read",
            "contents": "read",
        })
        self.assertNotIn("pull-requests: write", source)
        self.assertIn("github.event.repository.default_branch", source)
        self.assertEqual(
            checkout["with"]["ref"],
            "${{ github.event.repository.default_branch }}",
        )
        self.assertEqual(checkout["with"]["persist-credentials"], "false")
        self.assertIn("actions/download-artifact@", source)
        self.assertIn("CODEGUARD_VERIFICATION_SECRET", source)
        self.assertNotIn("refs/pull/", source)


if __name__ == "__main__":
    unittest.main()
