import unittest
from unittest.mock import patch

from app.services.github_api import GitHubClient, VERIFICATION_WORKFLOW_FILE


class GitHubVerificationRESTTests(unittest.TestCase):
    def test_workflow_dispatch_and_run_lookup_use_scoped_rest_endpoints(self):
        client = GitHubClient(token="installation-token")
        with patch.object(client, "_request", side_effect=[
            {"id": 123, "state": "active"},
            {},
            {"run_attempt": 2},
            {"run_attempt": 1},
        ]) as request:
            workflow = client.get_workflow("acme", "api")
            client.dispatch_workflow(
                "acme",
                "api",
                VERIFICATION_WORKFLOW_FILE,
                "main",
                {"candidate_id": "candidate-x"},
            )
            latest = client.get_workflow_run("acme", "api", 987)
            attempt = client.get_workflow_run_attempt("acme", "api", 987, 1)

        self.assertEqual(workflow["id"], 123)
        self.assertEqual(latest["run_attempt"], 2)
        self.assertEqual(attempt["run_attempt"], 1)
        self.assertEqual(
            request.call_args_list[0].args[:2],
            ("GET", "/repos/acme/api/actions/workflows/codeguard-r3-verify.yml"),
        )
        self.assertEqual(
            request.call_args_list[1].args,
            (
                "POST",
                "/repos/acme/api/actions/workflows/codeguard-r3-verify.yml/dispatches",
                {"ref": "main", "inputs": {"candidate_id": "candidate-x"}},
            ),
        )
        self.assertEqual(
            request.call_args_list[2].args[:2],
            ("GET", "/repos/acme/api/actions/runs/987"),
        )
        self.assertEqual(
            request.call_args_list[3].args[:2],
            ("GET", "/repos/acme/api/actions/runs/987/attempts/1"),
        )


if __name__ == "__main__":
    unittest.main()
