"""Candidate identity, verification-result validation, and lifecycle rules."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol


_COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{40,64}$")
_PATCH_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CANDIDATE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_TEST_STATUSES = {
    "passed", "failed", "skipped", "cancelled", "timed_out", "missing", "infra_error",
}
_WORKFLOW_CONCLUSIONS = {
    "success", "failure", "cancelled", "timed_out", "skipped",
    "action_required", "neutral", "stale", "startup_failure", "unknown",
}
MAX_RECORDED_TEST_LOG_CHARS = 1_000_000
MAX_STORED_TEST_EVIDENCE_CHARS = 16_000
MAX_RECORDED_TEST_COUNT = 1_000_000
_SECRET_PATTERNS = (
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"(?i)https?://[^:/@\s]+:[^/@\s]+@"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*"),
    re.compile(
        r"(?i)\b(authorization|api[_-]?key|access[_-]?token|password|secret|private[_-]?key)"
        r"(\s*[:=]\s*)([^\s,;]+)"
    ),
)


class CandidateState(str, Enum):
    GENERATED = "generated"
    PENDING_VERIFICATION = "pending_verification"
    PASSED = "passed"
    FAILED = "failed"
    VERIFICATION_ERROR = "verification_error"
    DISCARDED = "discarded"
    PUBLISHED = "published"


_ALLOWED_TRANSITIONS = {
    CandidateState.GENERATED: {CandidateState.PENDING_VERIFICATION},
    CandidateState.PENDING_VERIFICATION: {
        CandidateState.PASSED,
        CandidateState.FAILED,
        CandidateState.VERIFICATION_ERROR,
    },
    CandidateState.FAILED: {CandidateState.DISCARDED},
    CandidateState.PASSED: {CandidateState.PUBLISHED, CandidateState.DISCARDED},
    CandidateState.VERIFICATION_ERROR: set(),
    CandidateState.DISCARDED: set(),
    CandidateState.PUBLISHED: set(),
}


class CandidateVerificationError(RuntimeError):
    """Base class for candidate verification errors."""


class InvalidCandidateIdentity(CandidateVerificationError):
    pass


class InvalidVerificationSignature(CandidateVerificationError):
    pass


class CandidateStateConflict(CandidateVerificationError):
    pass


class CandidateStore(Protocol):
    def create(self, candidate: dict[str, Any]) -> dict[str, Any]: ...

    def get(self, candidate_id: str) -> dict[str, Any] | None: ...

    def transition(
        self,
        candidate_id: str,
        expected_state: CandidateState,
        transitions: list[CandidateState],
        updates: dict[str, Any],
        *,
        result_fingerprint: str | None = None,
        expected_identity: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    def claim_publication(
        self,
        candidate_id: str,
        claim_id: str,
        now: datetime,
        lease_until: datetime,
    ) -> dict[str, Any]: ...

    def finish_publication(
        self,
        candidate_id: str,
        claim_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]: ...

    def release_publication(
        self,
        candidate_id: str,
        claim_id: str,
        reason: str,
        now: datetime,
    ) -> None: ...


@dataclass(frozen=True)
class CandidateIdentity:
    repository_id: str
    pull_number: int
    base_sha: str
    head_sha: str
    candidate_id: str
    patch_sha256: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.repository_id, str)
            or not self.repository_id.isdigit()
            or int(self.repository_id) <= 0
        ):
            raise InvalidCandidateIdentity("repository_id must be a positive numeric ID.")
        if (
            isinstance(self.pull_number, bool)
            or not isinstance(self.pull_number, int)
            or self.pull_number <= 0
        ):
            raise InvalidCandidateIdentity("pull_number must be positive.")
        if (
            not isinstance(self.base_sha, str)
            or not isinstance(self.head_sha, str)
            or not _COMMIT_SHA.fullmatch(self.base_sha)
            or not _COMMIT_SHA.fullmatch(self.head_sha)
        ):
            raise InvalidCandidateIdentity("base_sha and head_sha must be commit SHAs.")
        if not isinstance(self.candidate_id, str) or not _CANDIDATE_ID.fullmatch(self.candidate_id):
            raise InvalidCandidateIdentity("candidate_id is invalid.")
        if not isinstance(self.patch_sha256, str) or not _PATCH_SHA256.fullmatch(self.patch_sha256):
            raise InvalidCandidateIdentity("patch_sha256 must be a lowercase SHA-256 digest.")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def patch_sha256(patch: str | bytes) -> str:
    value = patch.encode("utf-8") if isinstance(patch, str) else patch
    return hashlib.sha256(value).hexdigest()


def canonical_result(result: dict[str, Any]) -> bytes:
    return json.dumps(
        result,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _result_fingerprint(result: dict[str, Any]) -> str:
    fields = (
        "repository_id",
        "pull_number",
        "base_sha",
        "head_sha",
        "candidate_id",
        "patch_sha256",
        "workflow_run_id",
        "workflow_attempt",
        "conclusion",
        "artifact_valid",
    )
    decision = {field: result.get(field) for field in fields}
    return hashlib.sha256(canonical_result(decision)).hexdigest()


def sanitize_test_evidence(logs: str) -> tuple[str, bool]:
    evidence = logs[:MAX_STORED_TEST_EVIDENCE_CHARS]
    for pattern in _SECRET_PATTERNS:
        evidence = pattern.sub(
            lambda match: (
                f"{match.group(1)}{match.group(2)}[REDACTED]"
                if match.lastindex and match.lastindex >= 3
                else "[REDACTED]"
            ),
            evidence,
        )
    return evidence, len(logs) > MAX_STORED_TEST_EVIDENCE_CHARS


def sign_verification_result(result: dict[str, Any], secret: str | bytes) -> str:
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not key:
        raise ValueError("A verification signing key is required.")
    digest = hmac.new(key, canonical_result(result), hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def validate_state_transition(
    current: CandidateState,
    target: CandidateState,
) -> None:
    if target not in _ALLOWED_TRANSITIONS[current]:
        raise CandidateStateConflict(
            f"Transition from {current.value} to {target.value} is not allowed."
        )


def _identity_from_candidate(candidate: dict[str, Any]) -> CandidateIdentity:
    try:
        return CandidateIdentity(
            repository_id=str(candidate["repository_id"]),
            pull_number=candidate["pull_number"],
            base_sha=candidate["base_sha"],
            head_sha=candidate["head_sha"],
            candidate_id=candidate["candidate_id"],
            patch_sha256=candidate["patch_sha256"],
        )
    except (KeyError, TypeError) as exc:
        raise InvalidCandidateIdentity("Stored candidate identity is incomplete.") from exc


def _failure_updates(
    result: dict[str, Any],
    reason: str,
    now: datetime,
    *,
    candidate_patch: str | None = None,
) -> dict[str, Any]:
    logs = result.get("test_logs", "")
    log_characters = min(len(logs), MAX_RECORDED_TEST_LOG_CHARS) if isinstance(logs, str) else 0
    evidence, truncated = sanitize_test_evidence(logs) if isinstance(logs, str) else ("", False)
    if candidate_patch:
        evidence = evidence.replace(candidate_patch, "[CANDIDATE PATCH OMITTED]")
    status = result.get("test_status")
    conclusion = result.get("conclusion")
    workflow_run_id = result.get("workflow_run_id")
    workflow_attempt = result.get("workflow_attempt")
    if isinstance(workflow_run_id, bool):
        workflow_run_id = None
    elif isinstance(workflow_run_id, int):
        workflow_run_id = (
            str(workflow_run_id)
            if workflow_run_id > 0 and len(str(workflow_run_id)) <= 20
            else None
        )
    elif not (
        isinstance(workflow_run_id, str)
        and workflow_run_id.isdigit()
        and 0 < len(workflow_run_id) <= 20
        and int(workflow_run_id) > 0
    ):
        workflow_run_id = None
    return {
        "candidate_patch": None,
        "suggestion": None,
        "failure_metadata": {
            "reason": reason,
            "test_status": status if isinstance(status, str) and status in _TEST_STATUSES else "unknown",
            "conclusion": (
                conclusion
                if isinstance(conclusion, str) and conclusion in _WORKFLOW_CONCLUSIONS
                else "unknown"
            ),
            "workflow_run_id": workflow_run_id,
            "workflow_attempt": (
                workflow_attempt
                if isinstance(workflow_attempt, int)
                and not isinstance(workflow_attempt, bool)
                and workflow_attempt > 0
                else None
            ),
            "test_evidence": evidence,
            "test_logs_truncated": truncated,
            "test_log_characters": log_characters,
            "recorded_at": now,
        },
    }


def create_candidate(
    identity: CandidateIdentity,
    patch: str,
    store: CandidateStore,
    *,
    metadata: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not isinstance(patch, str) or not patch:
        raise InvalidCandidateIdentity("candidate patch must be non-empty text.")
    if patch_sha256(patch) != identity.patch_sha256:
        raise InvalidCandidateIdentity("patch_sha256 does not match the candidate patch.")
    candidate_metadata = metadata or {}
    reserved = {
        "candidate_id", "repository_id", "pull_number", "base_sha", "head_sha",
        "patch_sha256", "status", "candidate_patch", "state_history",
        "verification_result_fingerprint",
    }
    if reserved.intersection(candidate_metadata):
        raise InvalidCandidateIdentity("Candidate metadata contains reserved identity fields.")
    timestamp = now or datetime.now(timezone.utc)
    return store.create({
        **identity.as_dict(),
        **candidate_metadata,
        "status": CandidateState.GENERATED.value,
        "candidate_patch": patch,
        "failure_metadata": None,
        "verification_result_fingerprint": None,
        "state_history": [{
            "state": CandidateState.GENERATED.value,
            "at": timestamp,
        }],
        "created_at": timestamp,
        "updated_at": timestamp,
    })


def mark_pending_verification(
    candidate_id: str,
    store: CandidateStore,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    candidate = store.get(candidate_id)
    if candidate is None:
        raise KeyError(f"Candidate {candidate_id} was not found.")
    current = CandidateState(candidate["status"])
    target = CandidateState.PENDING_VERIFICATION
    validate_state_transition(current, target)
    timestamp = now or datetime.now(timezone.utc)
    history = list(candidate.get("state_history", []))
    history.append({"state": target.value, "at": timestamp})
    return store.transition(
        candidate_id,
        current,
        [target],
        {"state_history": history, "updated_at": timestamp},
        expected_identity=_identity_from_candidate(candidate).as_dict(),
    )


def mark_candidate_verification_error(
    candidate_id: str,
    reason: str,
    store: CandidateStore,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Discard a candidate when its trusted workflow cannot be started."""
    candidate = store.get(candidate_id)
    if candidate is None:
        raise KeyError(f"Candidate {candidate_id} was not found.")
    current = CandidateState(candidate["status"])
    target = CandidateState.VERIFICATION_ERROR
    validate_state_transition(current, target)
    timestamp = now or datetime.now(timezone.utc)
    history = list(candidate.get("state_history", []))
    history.append({"state": target.value, "at": timestamp})
    return store.transition(
        candidate_id,
        current,
        [target],
        {
            "candidate_patch": None,
            "suggestion": None,
            "failure_metadata": {
                "reason": reason,
                "test_status": "missing",
                "conclusion": "unknown",
                "workflow_run_id": None,
                "workflow_attempt": None,
                "test_evidence": "",
                "test_logs_truncated": False,
                "test_log_characters": 0,
                "recorded_at": timestamp,
            },
            "state_history": history,
            "updated_at": timestamp,
        },
        expected_identity=_identity_from_candidate(candidate).as_dict(),
    )


def discard_passed_candidate(
    candidate_id: str,
    reason: str,
    store: CandidateStore,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Discard a passed candidate if the PR becomes stale before publication."""
    candidate = store.get(candidate_id)
    if candidate is None:
        raise KeyError(f"Candidate {candidate_id} was not found.")
    current = CandidateState(candidate["status"])
    target = CandidateState.DISCARDED
    validate_state_transition(current, target)
    timestamp = now or datetime.now(timezone.utc)
    history = list(candidate.get("state_history", []))
    history.append({"state": target.value, "at": timestamp})
    return store.transition(
        candidate_id,
        current,
        [target],
        {
            "candidate_patch": None,
            "suggestion": None,
            "failure_metadata": {
                "reason": reason,
                "test_status": "passed",
                "conclusion": "success",
                "workflow_run_id": candidate.get("workflow_run_id"),
                "workflow_attempt": candidate.get("workflow_attempt"),
                "test_evidence": "",
                "test_logs_truncated": False,
                "test_log_characters": 0,
                "recorded_at": timestamp,
            },
            "state_history": history,
            "updated_at": timestamp,
        },
        expected_identity=_identity_from_candidate(candidate).as_dict(),
    )


def process_verification_result(
    candidate_id: str,
    result: dict[str, Any] | None,
    signature: str,
    secret: str | bytes,
    store: CandidateStore,
    *,
    current_base_sha: str | None,
    current_head_sha: str | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate an authenticated result and atomically apply its terminal state."""
    if result is None or not isinstance(result, dict):
        raise CandidateVerificationError("A signed verification result is required.")
    if not isinstance(secret, (str, bytes)) or not secret:
        raise CandidateVerificationError("Verification signing is not configured.")
    expected_signature = sign_verification_result(result, secret)
    if not isinstance(signature, str) or not hmac.compare_digest(
        signature,
        expected_signature,
    ):
        raise InvalidVerificationSignature("Verification result signature is invalid.")

    candidate = store.get(candidate_id)
    if candidate is None:
        raise KeyError(f"Candidate {candidate_id} was not found.")
    identity = _identity_from_candidate(candidate)
    fingerprint = _result_fingerprint(result)
    existing_fingerprint = candidate.get("verification_result_fingerprint")
    if existing_fingerprint is not None:
        if hmac.compare_digest(str(existing_fingerprint), fingerprint):
            return candidate
        raise CandidateStateConflict("A different verification result was already processed.")

    current_state = CandidateState(candidate["status"])
    if current_state is not CandidateState.PENDING_VERIFICATION:
        raise CandidateStateConflict(
            f"Candidate is {current_state.value}, not pending_verification."
        )

    timestamp = now or datetime.now(timezone.utc)
    history = list(candidate.get("state_history", []))
    identity_matches = result.get("candidate_id") == candidate_id and all(
        result.get(field) == value
        for field, value in identity.as_dict().items()
        if field != "patch_sha256"
    )
    patch_matches = (
        isinstance(candidate.get("candidate_patch"), str)
        and patch_sha256(candidate["candidate_patch"]) == identity.patch_sha256
        and result.get("patch_sha256") == identity.patch_sha256
    )
    commits_current = (
        current_base_sha == identity.base_sha
        and current_head_sha == identity.head_sha
        and result.get("base_sha") == current_base_sha
        and result.get("head_sha") == current_head_sha
    )

    workflow_run_id = result.get("workflow_run_id")
    workflow_attempt = result.get("workflow_attempt")
    if isinstance(workflow_run_id, bool) or not (
        isinstance(workflow_run_id, int) and workflow_run_id > 0
        and len(str(workflow_run_id)) <= 20
        or isinstance(workflow_run_id, str)
        and workflow_run_id.isdigit()
        and 0 < len(workflow_run_id) <= 20
        and int(workflow_run_id) > 0
    ):
        reason = "missing_workflow_run_id"
    elif (
        isinstance(workflow_attempt, bool)
        or not isinstance(workflow_attempt, int)
        or workflow_attempt <= 0
    ):
        reason = "missing_workflow_attempt"
    elif not identity_matches:
        reason = "candidate_identity_mismatch"
    elif result.get("patch_sha256") != identity.patch_sha256 or not patch_matches:
        reason = "candidate_patch_hash_mismatch"
    elif not commits_current:
        reason = "stale_commits"
    elif result.get("conclusion") == "success":
        reason = "" if result.get("artifact_valid") is True else "missing_test_result"
    elif result.get("conclusion") == "failure":
        reason = "failed"
    elif result.get("conclusion") in {"skipped", "cancelled", "timed_out"}:
        reason = str(result["conclusion"])
    elif result.get("conclusion") in _WORKFLOW_CONCLUSIONS:
        reason = "infrastructure_error"
    else:
        reason = "invalid_workflow_conclusion"

    if not reason:
        target = CandidateState.PASSED
        validate_state_transition(current_state, target)
        history.append({"state": target.value, "at": timestamp})
        updates = {
            "state_history": history,
            "verification_result_fingerprint": fingerprint,
            "workflow_run_id": str(workflow_run_id),
            "verification_metadata": {
                "conclusion": "success",
                "test_status": "passed",
                "tests_total": (
                    result["tests_total"]
                    if isinstance(result.get("tests_total"), int)
                    and not isinstance(result.get("tests_total"), bool)
                    and 0 <= result["tests_total"] <= MAX_RECORDED_TEST_COUNT
                    else 0
                ),
                "artifact_valid": True,
                "workflow_attempt": workflow_attempt,
                "recorded_at": timestamp,
            },
            "updated_at": timestamp,
        }
        return store.transition(
            candidate_id,
            current_state,
            [target],
            updates,
            result_fingerprint=fingerprint,
            expected_identity=identity.as_dict(),
        )

    if reason in {"failed", "skipped", "cancelled", "timed_out"}:
        transitions = [CandidateState.FAILED, CandidateState.DISCARDED]
    else:
        transitions = [CandidateState.VERIFICATION_ERROR]
    for state in transitions:
        validate_state_transition(
            CandidateState(history[-1]["state"]),
            state,
        )
        history.append({"state": state.value, "at": timestamp})
    updates = {
        **_failure_updates(
            result,
            reason,
            timestamp,
            candidate_patch=candidate.get("candidate_patch"),
        ),
        "state_history": history,
        "verification_result_fingerprint": fingerprint,
        "workflow_run_id": str(workflow_run_id) if workflow_run_id is not None else None,
        "workflow_attempt": workflow_attempt if isinstance(workflow_attempt, int) else None,
        "updated_at": timestamp,
    }
    return store.transition(
        candidate_id,
        current_state,
        transitions,
        updates,
        result_fingerprint=fingerprint,
        expected_identity=identity.as_dict(),
    )
