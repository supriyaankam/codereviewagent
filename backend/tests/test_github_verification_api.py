import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.auth import require_authenticated_user
from app.main import app
from app.services.github_verification_service import (
    CandidateIdentity,
    CandidateState,
    CandidateStateConflict,
    create_candidate,
    mark_pending_verification,
    patch_sha256,
    sign_verification_result,
    validate_state_transition,
)


class _MemoryStore:
    def __init__(self):
        self.candidates = {}

    def create(self, candidate):
        if candidate["candidate_id"] in self.candidates:
            raise CandidateStateConflict("Candidate already exists.")
        self.candidates[candidate["candidate_id"]] = dict(candidate)
        return dict(candidate)

    def get(self, candidate_id):
        candidate = self.candidates.get(candidate_id)
        return dict(candidate) if candidate is not None else None

    def transition(
        self,
        candidate_id,
        expected_state,
        transitions,
        updates,
        *,
        result_fingerprint=None,
        expected_identity=None,
    ):
        candidate = self.candidates[candidate_id]
        if candidate.get("verification_result_fingerprint") == result_fingerprint and result_fingerprint:
            return dict(candidate)
        if candidate["status"] != expected_state.value:
            raise CandidateStateConflict("Concurrent candidate transition.")
        if expected_identity and any(
            candidate.get(key) != value
            for key, value in expected_identity.items()
        ):
            raise CandidateStateConflict("Candidate identity changed.")
        state = expected_state
        for target in transitions:
            validate_state_transition(state, target)
            state = target
        candidate.update(updates)
        candidate["status"] = state.value
        if result_fingerprint:
            candidate["verification_result_fingerprint"] = result_fingerprint
        return dict(candidate)

    def claim_publication(self, candidate_id, claim_id, now, lease_until):
        candidate = self.candidates[candidate_id]
        if candidate["status"] == CandidateState.PUBLISHED.value:
            return dict(candidate)
        if candidate["status"] != CandidateState.PASSED.value:
            raise CandidateStateConflict("Only passed candidates can be published.")
        until = candidate.get("publication_claim_until")
        if candidate.get("publication_claim_id") and until and until > now:
            raise CandidateStateConflict("Publication is in progress.")
        candidate.update({
            "publication_claim_id": claim_id,
            "publication_claim_until": lease_until,
        })
        return dict(candidate)

    def finish_publication(self, candidate_id, claim_id, updates):
        candidate = self.candidates[candidate_id]
        if candidate.get("publication_claim_id") != claim_id:
            raise CandidateStateConflict("Publication claim changed.")
        history = list(candidate["state_history"])
        history.append({"state": CandidateState.PUBLISHED.value, "at": updates["published_at"]})
        candidate.update(updates)
        candidate.update({
            "status": CandidateState.PUBLISHED.value,
            "state_history": history,
            "publication_claim_id": None,
            "publication_claim_until": None,
        })
        return dict(candidate)

    def release_publication(self, candidate_id, claim_id, reason, now):
        candidate = self.candidates[candidate_id]
        if candidate.get("publication_claim_id") == claim_id:
            candidate.update({
                "publication_claim_id": None,
                "publication_claim_until": None,
            })


class _FakeGitHubClient:
    def __init__(self):
        self.base_sha = "a" * 40
        self.head_sha = "b" * 40
        self.reviews = 0
        self.comments = []
        self.dispatched = None
        self.workflow_conclusion = "success"
        self.latest_attempt = 1
        self.workflow_title_override = None

    def get_pull_request(self, _owner, _repo, _number):
        return {
            "state": "open",
            "base": {"sha": self.base_sha, "repo": {"id": 101}},
            "head": {"sha": self.head_sha},
        }

    def get_pull_request_files(self, _owner, _repo, _number):
        return [{
            "filename": "src/math_ops.py",
            "status": "modified",
            "patch": (
                "@@ -1,2 +1,2 @@\n"
                " def divide(value):\n"
                "-    return value / 0\n"
                "+    return value\n"
            ),
        }]

    def get_file_content(self, _owner, _repo, _path, _ref):
        return "def divide(value):\n    return value / 0\n"

    def get_workflow(self):
        return {"id": 12, "state": "active"}

    def get_repository(self, _owner, _repo):
        return {"default_branch": "main"}

    def dispatch_workflow(self, *args, **kwargs):
        self.dispatched = (args, kwargs)

    def get_workflow_run_attempt(self, _owner, _repo, _run_id, attempt):
        return {
            "repository": {"id": 101},
            "workflow_id": 12,
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": self.workflow_conclusion,
            "run_attempt": attempt,
            "head_branch": "main",
            "display_title": (
                self.workflow_title_override
                or f"CodeGuard verification: {self.candidate_id}"
            ),
        }

    def get_workflow_run(self, _owner, _repo, _run_id):
        return {
            "run_attempt": self.latest_attempt,
            "status": "completed",
            "conclusion": self.workflow_conclusion,
            "workflow_id": 12,
        }

    def get_pull_request_review_comments(self, *_args):
        return list(self.comments)

    def create_pull_request_review(
        self,
        _owner,
        _repo,
        _number,
        _head_sha,
        comments,
        _body,
    ):
        self.reviews += 1
        for comment in comments:
            self.comments.append({
                "id": 555,
                "pull_request_review_id": 777,
                "body": comment["body"],
            })
        return {"id": 777}

    def delete_pull_request_review(self, *_args):
        self.comments.clear()


class GitHubVerificationAPITests(unittest.TestCase):
    def setUp(self):
        self.store = _MemoryStore()
        self.github = _FakeGitHubClient()
        self.client = TestClient(app)
        app.dependency_overrides[require_authenticated_user] = lambda: "user-1"
        self.patches = [
            patch(
                "app.routers.github_verification.get_linked_github_repositories",
                return_value=[{"repository_id": "101", "full_name": "acme/api"}],
            ),
            patch(
                "app.routers.github_verification.get_linked_github_finding",
                return_value={
                    "id": "finding-1",
                    "title": "Possible division by zero",
                    "rule_id": "bug.division-by-zero",
                    "severity": "warning",
                    "line": 2,
                    "file_path": "src/math_ops.py",
                },
            ),
            patch(
                "app.routers.github_verification.get_linked_github_findings",
                return_value=[{
                    "id": "finding-1",
                    "review_id": "run-1:1",
                    "repository_id": "101",
                    "pull_number": 8,
                    "head_sha": "b" * 40,
                    "file_path": "src/math_ops.py",
                    "title": "Possible division by zero",
                    "line": 2,
                }],
            ),
            patch(
                "app.routers.github_verification.get_installation_token",
                return_value="test-installation-token",
            ),
            patch(
                "app.routers.github_verification.GitHubClient",
                return_value=self.github,
            ),
            patch(
                "app.routers.github_verification.FirestoreCandidateStore",
                return_value=self.store,
            ),
        ]
        for active_patch in self.patches:
            active_patch.start()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for active_patch in reversed(self.patches):
            active_patch.stop()
        app.dependency_overrides.pop(require_authenticated_user, None)

    def _create_candidate(self):
        source = self.github.get_file_content("", "", "", "")
        replacement = "def divide(value):\n    return value\n"
        fix = {
            "ai_available": True,
            "fixed_code": replacement,
            "syntax_valid": True,
            "original_region": source,
            "replacement_region": replacement,
            "patch_start_line": 1,
            "patch_start": 0,
            "patch_end": len(source),
        }
        with patch(
            "app.routers.github_verification.auto_fix_finding",
            return_value=fix,
        ):
            response = self.client.post(
                "/api/github/verification/candidates",
                json={
                    "repository_id": "101",
                    "pull_number": 8,
                    "file_path": "src/math_ops.py",
                    "finding": {
                        "title": "Possible division by zero",
                        "rule_id": "bug.division-by-zero",
                        "line": 2,
                    },
                },
            )
        self.assertEqual(response.status_code, 202, response.text)
        candidate_id = response.json()["candidate_id"]
        self.github.candidate_id = candidate_id
        return candidate_id

    def _seed_candidate(self):
        candidate_id = "candidate-" + "c" * 32
        self.github.candidate_id = candidate_id
        patch_text = json.dumps({
            "version": 1,
            "path": "src/math_ops.py",
            "original_sha256": "0" * 64,
            "start_line": 2,
            "end_line": 2,
            "replacement": "    return value\n",
        }, sort_keys=True, separators=(",", ":"))
        identity = CandidateIdentity(
            repository_id="101",
            pull_number=8,
            base_sha=self.github.base_sha,
            head_sha=self.github.head_sha,
            candidate_id=candidate_id,
            patch_sha256=patch_sha256(patch_text),
        )
        create_candidate(
            identity,
            patch_text,
            self.store,
            metadata={
                "full_name": "acme/api",
                "workflow_id": 12,
                "default_branch": "main",
                "suggestion": {
                    "path": "src/math_ops.py",
                    "start_line": 2,
                    "line": 2,
                    "replacement": "    return value\n",
                    "body": f"```suggestion\n    return value\n```\n<!-- codeguard-candidate:{candidate_id} -->",
                },
            },
        )
        mark_pending_verification(candidate_id, self.store)
        return candidate_id

    def _result(self, candidate_id, **overrides):
        candidate = self.store.get(candidate_id)
        return {
            "repository_id": candidate["repository_id"],
            "pull_number": candidate["pull_number"],
            "base_sha": candidate["base_sha"],
            "head_sha": candidate["head_sha"],
            "candidate_id": candidate_id,
            "patch_sha256": candidate["patch_sha256"],
            "workflow_run_id": 987654321,
            "workflow_attempt": 1,
            "conclusion": "success",
            "artifact_valid": True,
            "test_status": "passed",
            "tests_run": True,
            "tests_total": 3,
            "test_logs": "3 passed",
            **overrides,
        }

    def _post_result(self, candidate_id, result, signature=None):
        self.github.workflow_conclusion = result["conclusion"]
        with patch.dict("os.environ", {"CODEGUARD_VERIFICATION_SECRET": "test-secret"}):
            return self.client.post(
                f"/api/github/verification/candidates/{candidate_id}/results",
                content=json.dumps(result, sort_keys=True, separators=(",", ":")),
                headers={
                    "Content-Type": "application/json",
                    "X-CodeGuard-Signature": signature or sign_verification_result(result, "test-secret"),
                },
            )

    def test_selected_persisted_finding_generates_persists_and_dispatches_candidate(self):
        candidate_id = self._create_candidate()
        candidate = self.store.get(candidate_id)

        self.assertEqual(candidate["status"], CandidateState.PENDING_VERIFICATION.value)
        self.assertEqual(candidate["repository_id"], "101")
        self.assertEqual(candidate["head_sha"], self.github.head_sha)
        self.assertEqual(candidate["patch_sha256"], patch_sha256(candidate["candidate_patch"]))
        self.assertEqual(candidate["suggestion"]["line"], 2)
        self.assertIsNotNone(self.github.dispatched)

    def test_selectable_findings_are_scoped_to_the_authenticated_user(self):
        response = self.client.get(
            "/api/github/verification/findings",
            params={
                "repository_id": "101",
                "pull_number": 8,
                "head_sha": "b" * 40,
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["findings"]), 1)
        self.assertEqual(response.json()["findings"][0]["id"], "finding-1")

    def test_only_verified_success_publishes_github_suggestion(self):
        candidate_id = self._seed_candidate()
        result = self._result(candidate_id)

        response = self._post_result(candidate_id, result)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], CandidateState.PUBLISHED.value)
        self.assertEqual(self.github.reviews, 1)
        self.assertIn(candidate_id, self.github.comments[0]["body"])
        repeated = self._post_result(candidate_id, result)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(self.github.reviews, 1)

    def test_failed_tests_are_discarded_with_redacted_bounded_evidence(self):
        candidate_id = self._seed_candidate()
        result = self._result(
            candidate_id,
            conclusion="failure",
            test_status="failed",
            tests_total=2,
            test_logs="ghp_example_secret_value\n" + ("test output\n" * 5000),
        )

        response = self._post_result(candidate_id, result)
        candidate = self.store.get(candidate_id)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], CandidateState.DISCARDED.value)
        self.assertEqual(self.github.reviews, 0)
        self.assertIsNone(candidate["candidate_patch"])
        self.assertIsNone(candidate["suggestion"])
        evidence = candidate["failure_metadata"]["test_evidence"]
        self.assertLessEqual(len(evidence), 16_000)
        self.assertNotIn("ghp_example_secret_value", evidence)
        self.assertIn("[REDACTED]", evidence)

    def test_forged_passing_artifact_cannot_override_failed_workflow_conclusion(self):
        candidate_id = self._seed_candidate()
        result = self._result(
            candidate_id,
            conclusion="failure",
            test_status="passed",
            tests_run=True,
            tests_total=3,
        )

        response = self._post_result(candidate_id, result)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], CandidateState.DISCARDED.value)
        self.assertEqual(self.github.reviews, 0)
        self.assertIsNone(self.store.get(candidate_id)["candidate_patch"])

    def test_missing_artifact_cannot_publish_even_when_workflow_conclusion_succeeds(self):
        candidate_id = self._seed_candidate()
        result = self._result(
            candidate_id,
            artifact_valid=False,
            test_status="passed",
            tests_run=True,
            tests_total=3,
        )

        response = self._post_result(candidate_id, result)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertEqual(self.github.reviews, 0)
        self.assertIsNone(self.store.get(candidate_id)["candidate_patch"])

    def test_stale_pr_head_cannot_publish(self):
        candidate_id = self._seed_candidate()
        self.github.head_sha = "d" * 40

        response = self._post_result(candidate_id, self._result(candidate_id))

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertEqual(self.github.reviews, 0)

    def test_invalid_signature_does_not_change_candidate(self):
        candidate_id = self._seed_candidate()
        response = self._post_result(candidate_id, self._result(candidate_id), "sha256=invalid")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            self.store.get(candidate_id)["status"],
            CandidateState.PENDING_VERIFICATION.value,
        )

    def test_old_workflow_attempt_is_rejected_without_terminal_candidate_mutation(self):
        candidate_id = self._seed_candidate()
        self.github.latest_attempt = 2

        response = self._post_result(
            candidate_id,
            self._result(candidate_id, workflow_attempt=1),
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            self.store.get(candidate_id)["status"],
            CandidateState.PENDING_VERIFICATION.value,
        )

    def test_signed_result_from_another_workflow_is_persisted_as_verification_error(self):
        candidate_id = self._seed_candidate()
        self.github.workflow_title_override = "CodeGuard verification: candidate-other"

        response = self._post_result(candidate_id, self._result(candidate_id))

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertIsNone(self.store.get(candidate_id)["candidate_patch"])
        self.assertEqual(self.github.reviews, 0)


if __name__ == "__main__":
    unittest.main()
