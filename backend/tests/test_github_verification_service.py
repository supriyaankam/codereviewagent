import copy
import os
import socket
import threading
import unittest
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from unittest.mock import patch

from app.services.github_verification_service import (
    CandidateIdentity,
    CandidateState,
    CandidateStateConflict,
    InvalidCandidateIdentity,
    InvalidVerificationSignature,
    _result_fingerprint,
    create_candidate,
    mark_pending_verification,
    patch_sha256,
    process_verification_result,
    sign_verification_result,
    validate_state_transition,
)
from app.services.github_verification_store import FirestoreCandidateStore


def _local_firestore_emulator_available():
    host = os.getenv("FIRESTORE_EMULATOR_HOST", "").strip()
    if not host:
        return False
    try:
        hostname, port_text = host.rsplit(":", 1)
        port = int(port_text)
    except (ValueError, TypeError):
        return False
    if hostname not in {"localhost", "127.0.0.1", "::1"} or not 1 <= port <= 65535:
        return False
    try:
        with socket.create_connection((hostname, port), timeout=0.25):
            return True
    except OSError:
        return False


class _MemoryStore:
    def __init__(self):
        self.candidates = {}

    def create(self, candidate):
        candidate_id = candidate["candidate_id"]
        if candidate_id in self.candidates:
            raise CandidateStateConflict("Candidate already exists.")
        self.candidates[candidate_id] = copy.deepcopy(candidate)
        return copy.deepcopy(candidate)

    def get(self, candidate_id):
        candidate = self.candidates.get(candidate_id)
        return copy.deepcopy(candidate) if candidate is not None else None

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
        if (
            result_fingerprint is not None
            and candidate.get("verification_result_fingerprint") == result_fingerprint
        ):
            return copy.deepcopy(candidate)
        if candidate["status"] != expected_state.value:
            raise CandidateStateConflict("Concurrent or invalid state transition.")
        if expected_identity is not None and any(
            candidate.get(field) != value
            for field, value in expected_identity.items()
        ):
            raise CandidateStateConflict("Stored candidate identity changed.")
        state = expected_state
        for target in transitions:
            validate_state_transition(state, target)
            state = target
        candidate.update(copy.deepcopy(updates))
        candidate["status"] = state.value
        if result_fingerprint is not None:
            candidate["verification_result_fingerprint"] = result_fingerprint
        return copy.deepcopy(candidate)


class _Snapshot:
    def __init__(self, document_id, data):
        self.id = document_id
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return copy.deepcopy(self._data or {})


class _Reference:
    def __init__(self, collection, document_id):
        self.collection = collection
        self.id = document_id

    def create(self, data):
        if self.id in self.collection.documents:
            raise CandidateStateConflict("Candidate already exists.")
        self.collection.documents[self.id] = copy.deepcopy(data)

    def get(self, transaction=None):
        return _Snapshot(self.id, self.collection.documents.get(self.id))


class _Collection:
    def __init__(self):
        self.documents = {}

    def document(self, document_id):
        return _Reference(self, document_id)


class _Transaction:
    def update(self, reference, updates):
        reference.collection.documents[reference.id].update(copy.deepcopy(updates))


class _Database:
    def __init__(self):
        self.collections = {}

    def collection(self, name):
        return self.collections.setdefault(name, _Collection())

    def transaction(self):
        return _Transaction()


class GitHubVerificationServiceTests(unittest.TestCase):
    def setUp(self):
        self.store = _MemoryStore()
        self.secret = "unit-test-verification-secret"
        self.patch = "diff --git a/backend/app/example.py b/backend/app/example.py\n"
        self.identity = CandidateIdentity(
            repository_id="123456",
            pull_number=42,
            base_sha="a" * 40,
            head_sha="b" * 40,
            candidate_id="candidate-42",
            patch_sha256=patch_sha256(self.patch),
        )
        self.now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)

    def create_pending_candidate(self):
        create_candidate(self.identity, self.patch, self.store, now=self.now)
        mark_pending_verification(self.identity.candidate_id, self.store, now=self.now)

    def result(self, **overrides):
        return {
            **self.identity.as_dict(),
            "workflow_run_id": 987654321,
            "workflow_attempt": 1,
            "conclusion": "success",
            "artifact_valid": True,
            "test_status": "passed",
            "tests_run": True,
            "tests_total": 540,
            "test_logs": "baseline suite passed",
            **overrides,
        }

    def process(self, result, *, signature=None, base_sha=None, head_sha=None):
        return process_verification_result(
            self.identity.candidate_id,
            result,
            signature or sign_verification_result(result, self.secret),
            self.secret,
            self.store,
            current_base_sha=base_sha or self.identity.base_sha,
            current_head_sha=head_sha or self.identity.head_sha,
            now=self.now,
        )

    def test_candidate_identity_requires_valid_repository_pr_commits_and_hash(self):
        with self.assertRaises(InvalidCandidateIdentity):
            CandidateIdentity("0", 1, "a" * 40, "b" * 40, "candidate-x", "0" * 64)
        with self.assertRaises(InvalidCandidateIdentity):
            CandidateIdentity("123", 0, "a" * 40, "b" * 40, "candidate-x", "0" * 64)
        with self.assertRaises(InvalidCandidateIdentity):
            CandidateIdentity("123", 1, "not-a-sha", "b" * 40, "candidate-x", "0" * 64)
        with self.assertRaises(InvalidCandidateIdentity):
            CandidateIdentity("123", 1, "a" * 40, "b" * 40, "../candidate", "0" * 64)

    def test_candidate_creation_binds_exact_patch_hash(self):
        with self.assertRaises(InvalidCandidateIdentity):
            create_candidate(self.identity, self.patch + "tampered", self.store)
        candidate = create_candidate(self.identity, self.patch, self.store, now=self.now)
        self.assertEqual(candidate["status"], CandidateState.GENERATED.value)
        self.assertEqual(candidate["patch_sha256"], patch_sha256(candidate["candidate_patch"]))

    def test_state_transitions_are_strict_and_published_is_reserved(self):
        validate_state_transition(CandidateState.GENERATED, CandidateState.PENDING_VERIFICATION)
        validate_state_transition(CandidateState.PENDING_VERIFICATION, CandidateState.PASSED)
        validate_state_transition(CandidateState.FAILED, CandidateState.DISCARDED)
        with self.assertRaises(CandidateStateConflict):
            validate_state_transition(CandidateState.GENERATED, CandidateState.PASSED)
        validate_state_transition(CandidateState.PASSED, CandidateState.PUBLISHED)
        with self.assertRaises(CandidateStateConflict):
            validate_state_transition(CandidateState.GENERATED, CandidateState.PUBLISHED)

    def test_valid_signed_result_passes_and_duplicate_is_idempotent(self):
        self.create_pending_candidate()
        result = self.result()
        signature = sign_verification_result(result, self.secret)

        first = self.process(result, signature=signature)
        repeated = self.process(result, signature=signature)

        self.assertEqual(first["status"], CandidateState.PASSED.value)
        self.assertEqual(repeated["status"], CandidateState.PASSED.value)
        self.assertNotIn("test_logs", first)
        self.assertNotIn("test_logs", first.get("verification_metadata", {}))
        persisted = self.store.get(self.identity.candidate_id)
        self.assertNotIn("test_logs", persisted)
        self.assertNotIn("test_logs", persisted.get("verification_metadata", {}))
        self.assertEqual(
            _result_fingerprint(result),
            _result_fingerprint(self.result(test_logs="different logs")),
        )
        self.assertEqual(
            [entry["state"] for entry in first["state_history"]],
            ["generated", "pending_verification", "passed"],
        )
        self.assertEqual(first["verification_result_fingerprint"], repeated["verification_result_fingerprint"])

    def test_invalid_signature_does_not_change_pending_candidate(self):
        self.create_pending_candidate()
        result = self.result()

        with patch(
            "app.services.github_verification_service.hmac.compare_digest",
            wraps=__import__("hmac").compare_digest,
        ) as constant_time_compare:
            with self.assertRaises(InvalidVerificationSignature):
                self.process(result, signature="sha256=invalid")
        constant_time_compare.assert_called_once()

        candidate = self.store.get(self.identity.candidate_id)
        self.assertEqual(candidate["status"], CandidateState.PENDING_VERIFICATION.value)
        self.assertIsNone(candidate["verification_result_fingerprint"])

    def test_invalid_signature_does_not_mutate_firestore_candidate(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        from firebase_admin import firestore

        with patch.object(firestore, "transactional", side_effect=lambda function: function):
            create_candidate(self.identity, self.patch, store, now=self.now)
            mark_pending_verification(self.identity.candidate_id, store, now=self.now)
        before = store.get(self.identity.candidate_id)

        with self.assertRaises(InvalidVerificationSignature):
            process_verification_result(
                self.identity.candidate_id,
                self.result(),
                "sha256=invalid",
                self.secret,
                store,
                current_base_sha=self.identity.base_sha,
                current_head_sha=self.identity.head_sha,
                now=self.now,
            )

        self.assertEqual(store.get(self.identity.candidate_id), before)

    def test_identity_patch_hash_and_stale_commit_mismatches_fail_closed(self):
        cases = (
            ({"repository_id": "654321"}, self.identity.base_sha, self.identity.head_sha, "candidate_identity_mismatch"),
            ({"pull_number": 41}, self.identity.base_sha, self.identity.head_sha, "candidate_identity_mismatch"),
            ({"base_sha": "c" * 40}, self.identity.base_sha, self.identity.head_sha, "candidate_identity_mismatch"),
            ({"head_sha": "c" * 40}, self.identity.base_sha, self.identity.head_sha, "candidate_identity_mismatch"),
            ({"candidate_id": "other-candidate"}, self.identity.base_sha, self.identity.head_sha, "candidate_identity_mismatch"),
            ({"patch_sha256": "0" * 64}, self.identity.base_sha, self.identity.head_sha, "candidate_patch_hash_mismatch"),
            ({}, "c" * 40, self.identity.head_sha, "stale_commits"),
            ({}, self.identity.base_sha, "c" * 40, "stale_commits"),
        )
        for override, current_base, current_head, expected_reason in cases:
            with self.subTest(override=override, expected_reason=expected_reason):
                self.store = _MemoryStore()
                self.create_pending_candidate()
                result = self.result(**override)
                processed = self.process(
                    result,
                    base_sha=current_base,
                    head_sha=current_head,
                )
                self.assertEqual(processed["status"], CandidateState.VERIFICATION_ERROR.value)
                self.assertEqual(processed["failure_metadata"]["reason"], expected_reason)
                self.assertIsNone(processed["candidate_patch"])

    def test_candidate_patch_mutation_before_result_fails_closed(self):
        self.create_pending_candidate()
        self.store.candidates[self.identity.candidate_id]["candidate_patch"] = "tampered patch"

        processed = self.process(self.result())

        self.assertEqual(processed["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertEqual(
            processed["failure_metadata"]["reason"],
            "candidate_patch_hash_mismatch",
        )
        self.assertIsNone(processed["candidate_patch"])

    def test_missing_result_is_an_error_and_cannot_pass(self):
        self.create_pending_candidate()
        result = self.result(
            test_status="missing",
            artifact_valid=False,
            tests_run=False,
            tests_total=0,
        )

        processed = self.process(result)

        self.assertEqual(processed["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertEqual(processed["failure_metadata"]["reason"], "missing_test_result")
        self.assertIsNone(processed["candidate_patch"])

    def test_cancellation_timeout_and_test_failure_are_discarded_with_metadata(self):
        for conclusion, reason in (
            ("cancelled", "cancelled"),
            ("timed_out", "timed_out"),
            ("failure", "failed"),
            ("skipped", "skipped"),
        ):
            with self.subTest(conclusion=conclusion):
                self.store = _MemoryStore()
                self.create_pending_candidate()
                result = self.result(
                    conclusion=conclusion,
                    test_status=reason,
                    tests_run=False,
                    tests_total=0,
                    test_logs="failure details",
                )
                processed = self.process(result)
                self.assertEqual(processed["status"], CandidateState.DISCARDED.value)
                self.assertEqual(
                    [entry["state"] for entry in processed["state_history"]][-2:],
                    ["failed", "discarded"],
                )
                self.assertEqual(processed["failure_metadata"]["reason"], reason)
                self.assertEqual(processed["failure_metadata"]["test_evidence"], "failure details")
                self.assertFalse(processed["failure_metadata"]["test_logs_truncated"])
                self.assertEqual(processed["failure_metadata"]["test_log_characters"], len("failure details"))
                self.assertIn("failure details", repr(processed["failure_metadata"]))
                self.assertIsNone(processed["candidate_patch"])

    def test_failure_metadata_omits_patch_and_secret_markers_and_caps_log_length(self):
        self.create_pending_candidate()
        secret_marker = "ghp_example_secret_value"
        result = self.result(
            conclusion="failure",
            test_status="failed",
            tests_run=True,
            tests_total=1,
            test_logs=f"{secret_marker}\n{self.patch}\n" + ("x" * 1_100_000),
        )

        processed = self.process(result)
        metadata = processed["failure_metadata"]

        self.assertEqual(metadata["test_log_characters"], 1_000_000)
        self.assertLessEqual(len(metadata["test_evidence"]), 16_000)
        self.assertTrue(metadata["test_logs_truncated"])
        self.assertIn("[REDACTED]", repr(metadata))
        self.assertNotIn(secret_marker, repr(metadata))
        self.assertNotIn(self.patch, repr(metadata))
        self.assertIsNone(processed["candidate_patch"])

    def test_concurrent_duplicate_firestore_results_are_idempotent(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        lock = threading.Lock()
        result = self.result()
        signature = sign_verification_result(result, self.secret)

        def serialized_transaction(function):
            def execute(transaction):
                with lock:
                    return function(transaction)
            return execute

        with patch("app.services.github_verification_store.firestore.transactional", serialized_transaction):
            create_candidate(self.identity, self.patch, store, now=self.now)
            mark_pending_verification(self.identity.candidate_id, store, now=self.now)

            def process_one():
                return process_verification_result(
                    self.identity.candidate_id,
                    result,
                    signature,
                    self.secret,
                    store,
                    current_base_sha=self.identity.base_sha,
                    current_head_sha=self.identity.head_sha,
                    now=self.now,
                )

            with ThreadPoolExecutor(max_workers=8) as executor:
                outcomes = list(executor.map(lambda _index: process_one(), range(16)))

        self.assertTrue(all(item["status"] == CandidateState.PASSED.value for item in outcomes))
        histories = [item["state_history"] for item in outcomes]
        self.assertTrue(all(history == histories[0] for history in histories))
        self.assertEqual(
            [item["state"] for item in histories[0]],
            ["generated", "pending_verification", "passed"],
        )

    def test_concurrent_conflicting_firestore_results_allow_only_one_winner(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        lock = threading.Lock()
        barrier = threading.Barrier(2)
        results = (
            self.result(),
            self.result(
                conclusion="failure",
                test_status="failed",
                tests_run=True,
                tests_total=540,
            ),
        )
        signed = [
            (result, sign_verification_result(result, self.secret))
            for result in results
        ]

        def serialized_transaction(function):
            def execute(transaction):
                with lock:
                    return function(transaction)
            return execute

        with patch("app.services.github_verification_store.firestore.transactional", serialized_transaction):
            create_candidate(self.identity, self.patch, store, now=self.now)
            mark_pending_verification(self.identity.candidate_id, store, now=self.now)

            def process_one(item):
                result, signature = item
                barrier.wait()
                try:
                    processed = process_verification_result(
                        self.identity.candidate_id,
                        result,
                        signature,
                        self.secret,
                        store,
                        current_base_sha=self.identity.base_sha,
                        current_head_sha=self.identity.head_sha,
                        now=self.now,
                    )
                    return processed["status"]
                except CandidateStateConflict:
                    return "conflict"

            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(executor.map(process_one, signed))

        self.assertEqual(sum(outcome != "conflict" for outcome in outcomes), 1)
        self.assertEqual(sum(outcome == "conflict" for outcome in outcomes), 1)
        persisted = store.get(self.identity.candidate_id)
        self.assertIn(
            persisted["status"],
            {CandidateState.PASSED.value, CandidateState.DISCARDED.value},
        )
        self.assertEqual(persisted["state_history"][-1]["state"], persisted["status"])

    def test_firestore_transaction_rechecks_patch_after_service_validation(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        from firebase_admin import firestore

        with patch.object(firestore, "transactional", side_effect=lambda function: function):
            create_candidate(self.identity, self.patch, store, now=self.now)
            mark_pending_verification(self.identity.candidate_id, store, now=self.now)

        def mutate_before_transaction(function):
            def execute(transaction):
                database.collection("github_verification_candidates").documents[
                    self.identity.candidate_id
                ]["candidate_patch"] = "changed after service validation"
                return function(transaction)
            return execute

        result = self.result()
        signature = sign_verification_result(result, self.secret)
        with patch(
            "app.services.github_verification_store.firestore.transactional",
            mutate_before_transaction,
        ):
            with self.assertRaises(CandidateStateConflict):
                process_verification_result(
                    self.identity.candidate_id,
                    result,
                    signature,
                    self.secret,
                    store,
                    current_base_sha=self.identity.base_sha,
                    current_head_sha=self.identity.head_sha,
                    now=self.now,
                )

        persisted = store.get(self.identity.candidate_id)
        self.assertEqual(persisted["status"], CandidateState.PENDING_VERIFICATION.value)
        self.assertEqual(
            persisted["candidate_patch"],
            "changed after service validation",
        )

    def test_success_uses_workflow_conclusion_and_artifact_validity_not_diagnostic_fields(self):
        self.create_pending_candidate()
        result = self.result(
            test_status="failed",
            tests_run=False,
            tests_total=0,
        )
        processed = self.process(result)
        self.assertEqual(processed["status"], CandidateState.PASSED.value)

        self.store = _MemoryStore()
        self.create_pending_candidate()
        result = self.result(artifact_valid=False)
        processed = self.process(result)
        self.assertEqual(processed["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertEqual(processed["failure_metadata"]["reason"], "missing_test_result")

        self.store = _MemoryStore()
        self.create_pending_candidate()
        result = self.result(conclusion="startup_failure", test_status="passed")
        processed = self.process(result)
        self.assertEqual(processed["status"], CandidateState.VERIFICATION_ERROR.value)
        self.assertEqual(processed["failure_metadata"]["reason"], "infrastructure_error")

    def test_conflicting_repeat_result_is_rejected(self):
        self.create_pending_candidate()
        first = self.result()
        self.process(first)
        changed = self.result(
            test_status="failed",
            conclusion="failure",
            test_logs="different signed result",
        )
        with self.assertRaises(CandidateStateConflict):
            self.process(changed)

    def test_firestore_store_persists_terminal_failure_and_clears_patch(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        result = self.result(
            conclusion="cancelled",
            test_status="cancelled",
            tests_run=False,
            tests_total=0,
            test_logs="cancelled by operator",
        )
        signature = sign_verification_result(result, self.secret)

        from unittest.mock import patch
        from firebase_admin import firestore

        with patch.object(firestore, "transactional", side_effect=lambda function: function):
            create_candidate(self.identity, self.patch, store, now=self.now)
            mark_pending_verification(self.identity.candidate_id, store, now=self.now)
            processed = process_verification_result(
                self.identity.candidate_id,
                result,
                signature,
                self.secret,
                store,
                current_base_sha=self.identity.base_sha,
                current_head_sha=self.identity.head_sha,
                now=self.now,
            )
            repeated = process_verification_result(
                self.identity.candidate_id,
                result,
                signature,
                self.secret,
                store,
                current_base_sha=self.identity.base_sha,
                current_head_sha=self.identity.head_sha,
                now=self.now,
            )
        persisted = store.get(self.identity.candidate_id)

        self.assertEqual(processed["status"], CandidateState.DISCARDED.value)
        self.assertEqual(repeated["state_history"], processed["state_history"])
        self.assertEqual(
            persisted["failure_metadata"]["test_evidence"],
            "cancelled by operator",
        )
        self.assertIsNone(persisted["candidate_patch"])

    def test_firestore_store_rejects_direct_publish_transition(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        create_candidate(self.identity, self.patch, store, now=self.now)

        with self.assertRaises(CandidateStateConflict):
            store.transition(
                self.identity.candidate_id,
                CandidateState.GENERATED,
                [CandidateState.PUBLISHED],
                {"updated_at": self.now},
            )

        self.assertEqual(
            store.get(self.identity.candidate_id)["status"],
            CandidateState.GENERATED.value,
        )

    def test_firestore_publication_claim_prevents_duplicates_and_is_retryable(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        from firebase_admin import firestore

        with patch.object(firestore, "transactional", side_effect=lambda function: function):
            create_candidate(self.identity, self.patch, store, now=self.now)
            mark_pending_verification(self.identity.candidate_id, store, now=self.now)
            process_verification_result(
                self.identity.candidate_id,
                self.result(),
                sign_verification_result(self.result(), self.secret),
                self.secret,
                store,
                current_base_sha=self.identity.base_sha,
                current_head_sha=self.identity.head_sha,
                now=self.now,
            )
            store.claim_publication(
                self.identity.candidate_id,
                "claim-one",
                self.now,
                self.now + timedelta(minutes=5),
            )
            with self.assertRaises(CandidateStateConflict):
                store.claim_publication(
                    self.identity.candidate_id,
                    "claim-two",
                    self.now,
                    self.now + timedelta(minutes=5),
                )
            store.release_publication(
                self.identity.candidate_id,
                "claim-one",
                "temporary_publish_failure",
                self.now,
            )
            store.claim_publication(
                self.identity.candidate_id,
                "claim-two",
                self.now,
                self.now + timedelta(minutes=5),
            )
            published = store.finish_publication(
                self.identity.candidate_id,
                "claim-two",
                {"published_at": self.now, "published_comment_id": "321"},
            )

        self.assertEqual(published["status"], CandidateState.PUBLISHED.value)
        self.assertEqual(published["published_comment_id"], "321")
        self.assertEqual(published["state_history"][-1]["state"], "published")

    def test_firestore_store_rejects_document_and_candidate_id_mismatch(self):
        database = _Database()
        store = FirestoreCandidateStore(database=database)
        create_candidate(self.identity, self.patch, store, now=self.now)
        database.collection("github_verification_candidates").documents[
            self.identity.candidate_id
        ]["candidate_id"] = "different-candidate"

        with self.assertRaises(CandidateStateConflict):
            store.get(self.identity.candidate_id)

        def direct_transaction(function):
            return lambda transaction: function(transaction)

        with patch(
            "app.services.github_verification_store.firestore.transactional",
            direct_transaction,
        ):
            with self.assertRaises(CandidateStateConflict):
                store.transition(
                    self.identity.candidate_id,
                    CandidateState.GENERATED,
                    [CandidateState.PENDING_VERIFICATION],
                    {"updated_at": self.now},
                )

    def test_invalid_workflow_run_ids_fail_closed(self):
        invalid_ids = (True, 0, -1, "", "not-numeric", "9" * 21)
        for run_id in invalid_ids:
            with self.subTest(workflow_run_id=run_id):
                self.store = _MemoryStore()
                self.create_pending_candidate()
                result = self.result(workflow_run_id=run_id)

                processed = self.process(result)

                self.assertEqual(
                    processed["status"],
                    CandidateState.VERIFICATION_ERROR.value,
                )
                self.assertEqual(
                    processed["failure_metadata"]["reason"],
                    "missing_workflow_run_id",
                )
                self.assertIsNone(processed["candidate_patch"])

    def test_workflow_attempt_is_required_and_part_of_replay_identity(self):
        self.create_pending_candidate()
        missing_attempt = self.process(self.result(workflow_attempt=0))
        self.assertEqual(
            missing_attempt["failure_metadata"]["reason"],
            "missing_workflow_attempt",
        )

        self.store = _MemoryStore()
        self.create_pending_candidate()
        first = self.result(workflow_attempt=1)
        self.process(first)
        with self.assertRaises(CandidateStateConflict):
            self.process(self.result(workflow_attempt=2))


@unittest.skipUnless(
    _local_firestore_emulator_available(),
    "A local FIRESTORE_EMULATOR_HOST is required for transactional integration tests.",
)
class FirestoreVerificationConcurrencyTests(unittest.TestCase):
    def setUp(self):
        from google.cloud import firestore as cloud_firestore

        self.database = cloud_firestore.Client(project="codeguard-verification-test")
        self.store = FirestoreCandidateStore(database=self.database)
        self.secret = "firestore-emulator-test-signing-key"
        self.candidate_id = f"candidate-{uuid4().hex}"
        self.patch = f"patch for {self.candidate_id}"
        self.identity = CandidateIdentity(
            repository_id="987654",
            pull_number=51,
            base_sha="c" * 40,
            head_sha="d" * 40,
            candidate_id=self.candidate_id,
            patch_sha256=patch_sha256(self.patch),
        )
        create_candidate(self.identity, self.patch, self.store)
        mark_pending_verification(self.candidate_id, self.store)

    def tearDown(self):
        self.database.collection("github_verification_candidates").document(
            self.candidate_id
        ).delete()

    def _process(self, result, signature):
        return process_verification_result(
            self.candidate_id,
            result,
            signature,
            self.secret,
            self.store,
            current_base_sha=self.identity.base_sha,
            current_head_sha=self.identity.head_sha,
        )

    def _result(self, **overrides):
        return {
            **self.identity.as_dict(),
            "workflow_run_id": 987654321,
            "workflow_attempt": 1,
            "conclusion": "success",
            "artifact_valid": True,
            "test_status": "passed",
            "tests_run": True,
            "tests_total": 10,
            "test_logs": "test run",
            **overrides,
        }

    def test_concurrent_duplicate_results_are_transactionally_idempotent(self):
        result = self._result()
        signature = sign_verification_result(result, self.secret)
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(
                lambda _index: self._process(result, signature),
                range(16),
            ))

        self.assertTrue(all(item["status"] == CandidateState.PASSED.value for item in results))
        persisted = self.store.get(self.candidate_id)
        self.assertEqual(persisted["status"], CandidateState.PASSED.value)
        self.assertEqual(
            [entry["state"] for entry in persisted["state_history"]],
            ["generated", "pending_verification", "passed"],
        )

    def test_concurrent_conflicting_results_commit_at_most_one_terminal_outcome(self):
        from concurrent.futures import wait

        results = (
            self._result(),
            self._result(
                conclusion="failure",
                test_status="failed",
                tests_run=True,
                tests_total=10,
            ),
        )
        signed = [
            (result, sign_verification_result(result, self.secret))
            for result in results
        ]
        barrier = threading.Barrier(2)

        def process(item):
            result, signature = item
            barrier.wait()
            try:
                return self._process(result, signature)["status"]
            except CandidateStateConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(process, item) for item in signed]
            wait(futures)
            outcomes = [future.result() for future in futures]

        self.assertEqual(sum(value != "conflict" for value in outcomes), 1)
        self.assertEqual(sum(value == "conflict" for value in outcomes), 1)
        persisted = self.store.get(self.candidate_id)
        self.assertIn(
            persisted["status"],
            {CandidateState.PASSED.value, CandidateState.DISCARDED.value},
        )
        self.assertEqual(persisted["state_history"][-1]["state"], persisted["status"])


if __name__ == "__main__":
    unittest.main()
