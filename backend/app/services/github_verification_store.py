
"""Transactional Firestore storage for candidate verification state."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from firebase_admin import firestore
from google.api_core.exceptions import Aborted

from app.services.firebase_service import get_db
from app.services.github_verification_service import (
    CandidateState,
    CandidateStateConflict,
    patch_sha256,
    validate_state_transition,
)

COLLECTION = "github_verification_candidates"


class FirestoreCandidateStore:
    def __init__(self, database=None):
        self._database = database

    @property
    def database(self):
        return self._database or get_db()

    def _reference(self, candidate_id: str):
        return self.database.collection(COLLECTION).document(candidate_id)

    def create(self, candidate: dict[str, Any]) -> dict[str, Any]:
        reference = self._reference(candidate["candidate_id"])
        reference.create(candidate)
        return {**candidate}

    def get(self, candidate_id: str) -> dict[str, Any] | None:
        snapshot = self._reference(candidate_id).get()

        if not snapshot.exists:
            return None

        data = snapshot.to_dict() or {}

        if data.get("candidate_id") != snapshot.id:
            raise CandidateStateConflict(
                "Stored candidate ID does not match its document ID."
            )

        return {"candidate_id": snapshot.id, **data}

    def transition(
        self,
        candidate_id: str,
        expected_state: CandidateState,
        transitions: list[CandidateState],
        updates: dict[str, Any],
        *,
        result_fingerprint: str | None = None,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]:

        if not transitions:
            raise CandidateStateConflict(
                "At least one state transition is required."
            )

        state = expected_state

        for target in transitions:
            validate_state_transition(state, target)
            state = target

        reference = self._reference(candidate_id)

        def apply(transaction):
            snapshot = reference.get(transaction=transaction)

            if not snapshot.exists:
                raise KeyError(f"Candidate {candidate_id} was not found.")

            current = snapshot.to_dict() or {}

            if current.get("candidate_id") != snapshot.id:
                raise CandidateStateConflict(
                    "Stored candidate ID does not match its document ID."
                )

            if expected_identity is not None and any(
                current.get(field) != value
                for field, value in expected_identity.items()
            ):
                raise CandidateStateConflict(
                    "Stored candidate identity changed."
                )

            candidate_patch = current.get("candidate_patch")

            if (
                not isinstance(candidate_patch, str)
                or patch_sha256(candidate_patch) != current.get("patch_sha256")
            ):
                raise CandidateStateConflict(
                    "Stored candidate patch hash does not match."
                )

            current_state = CandidateState(current["status"])

            if (
                result_fingerprint is not None
                and current.get("verification_result_fingerprint")
                == result_fingerprint
            ):
                return {"candidate_id": snapshot.id, **current}

            if current_state is not expected_state:
                raise CandidateStateConflict(
                    f"Candidate is {current_state.value}, "
                    f"not {expected_state.value}."
                )

            updated = {
                **updates,
                "status": state.value,
                "updated_at": updates.get(
                    "updated_at",
                    datetime.now(timezone.utc),
                ),
            }

            transaction.update(reference, updated)

            return {
                "candidate_id": snapshot.id,
                **current,
                **updated,
            }

        # Retry only transient Firestore transaction-abort errors.
        # Each retry creates a fresh transaction.
        max_attempts = 4

        for attempt in range(max_attempts):
            transaction = self.database.transaction()

            try:
                return firestore.transactional(apply)(transaction)

            except (Aborted, ValueError) as exc:
                retryable = (
                    isinstance(exc, Aborted)
                    or isinstance(exc.__cause__, Aborted)
                )

                if not retryable or attempt == max_attempts - 1:
                    raise

                time.sleep(0.05 * (2 ** attempt))

        raise RuntimeError("Firestore transaction retry limit exceeded.")

    def claim_publication(
        self,
        candidate_id: str,
        claim_id: str,
        now: datetime,
        lease_until: datetime,
    ) -> dict[str, Any]:
        reference = self._reference(candidate_id)

        def apply(transaction):
            snapshot = reference.get(transaction=transaction)
            if not snapshot.exists:
                raise KeyError(f"Candidate {candidate_id} was not found.")
            current = snapshot.to_dict() or {}
            if current.get("candidate_id") != snapshot.id:
                raise CandidateStateConflict(
                    "Stored candidate ID does not match its document ID."
                )
            if current.get("status") == CandidateState.PUBLISHED.value:
                return {"candidate_id": snapshot.id, **current}
            if current.get("status") != CandidateState.PASSED.value:
                raise CandidateStateConflict(
                    "Only a passed candidate can be published."
                )
            if (
                not isinstance(current.get("candidate_patch"), str)
                or patch_sha256(current["candidate_patch"]) != current.get("patch_sha256")
            ):
                raise CandidateStateConflict(
                    "Stored candidate patch hash does not match."
                )

            existing_until = current.get("publication_claim_until")
            if (
                current.get("publication_claim_id")
                and isinstance(existing_until, datetime)
                and existing_until > now
            ):
                raise CandidateStateConflict(
                    "Candidate publication is already in progress."
                )

            events = list(current.get("audit_events", []))
            events.append({"event": "publication_claimed", "at": now})
            updates = {
                "publication_claim_id": claim_id,
                "publication_claim_until": lease_until,
                "audit_events": events,
                "updated_at": now,
            }
            transaction.update(reference, updates)
            return {"candidate_id": snapshot.id, **current, **updates}

        return firestore.transactional(apply)(self.database.transaction())

    def finish_publication(
        self,
        candidate_id: str,
        claim_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        reference = self._reference(candidate_id)

        def apply(transaction):
            snapshot = reference.get(transaction=transaction)
            if not snapshot.exists:
                raise KeyError(f"Candidate {candidate_id} was not found.")
            current = snapshot.to_dict() or {}
            if (
                current.get("candidate_id") != snapshot.id
                or current.get("status") != CandidateState.PASSED.value
                or current.get("publication_claim_id") != claim_id
            ):
                raise CandidateStateConflict(
                    "Candidate publication claim is no longer valid."
                )
            candidate_patch = current.get("candidate_patch")
            if (
                not isinstance(candidate_patch, str)
                or patch_sha256(candidate_patch) != current.get("patch_sha256")
            ):
                raise CandidateStateConflict(
                    "Stored candidate patch hash does not match."
                )

            validate_state_transition(CandidateState.PASSED, CandidateState.PUBLISHED)
            history = list(current.get("state_history", []))
            timestamp = updates.get("published_at", datetime.now(timezone.utc))
            history.append({"state": CandidateState.PUBLISHED.value, "at": timestamp})
            events = list(current.get("audit_events", []))
            events.append({"event": "published", "at": timestamp})
            completed = {
                **updates,
                "status": CandidateState.PUBLISHED.value,
                "state_history": history,
                "audit_events": events,
                "publication_claim_id": None,
                "publication_claim_until": None,
                "updated_at": timestamp,
            }
            transaction.update(reference, completed)
            return {"candidate_id": snapshot.id, **current, **completed}

        return firestore.transactional(apply)(self.database.transaction())

    def release_publication(
        self,
        candidate_id: str,
        claim_id: str,
        reason: str,
        now: datetime,
    ) -> None:
        reference = self._reference(candidate_id)

        def apply(transaction):
            snapshot = reference.get(transaction=transaction)
            if not snapshot.exists:
                raise KeyError(f"Candidate {candidate_id} was not found.")
            current = snapshot.to_dict() or {}
            if current.get("publication_claim_id") != claim_id:
                return
            events = list(current.get("audit_events", []))
            events.append({
                "event": "publication_failed",
                "reason": reason,
                "at": now,
            })
            transaction.update(reference, {
                "publication_claim_id": None,
                "publication_claim_until": None,
                "audit_events": events,
                "updated_at": now,
            })
        firestore.transactional(apply)(self.database.transaction())
