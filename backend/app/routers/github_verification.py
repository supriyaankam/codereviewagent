"""User-selected PR fix candidates and authenticated CI result intake."""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth import require_authenticated_user
from app.services.auto_fix_service import auto_fix_finding
from app.services.github_api import (
    GitHubAPIError,
    GitHubClient,
    VERIFICATION_WORKFLOW_FILE,
)
from app.services.github_app_auth import get_installation_token
from app.services.github_diff import detect_language_from_path, parse_changed_lines
from app.services.github_fix_candidate import (
    InvalidSuggestedChange,
    build_suggested_change,
    suggested_change_body,
)
from app.services.firebase_service import (
    get_linked_github_repositories,
    get_linked_github_finding,
    get_linked_github_findings,
)
from app.services.github_verification_service import (
    CandidateIdentity,
    CandidateState,
    CandidateStateConflict,
    InvalidCandidateIdentity,
    create_candidate,
    discard_passed_candidate,
    mark_candidate_verification_error,
    mark_pending_verification,
    patch_sha256,
    process_verification_result,
    sign_verification_result,
)
from app.services.github_verification_store import FirestoreCandidateStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/github/verification", tags=["github-verification"])
_SHA = re.compile(r"^[0-9a-fA-F]{40,64}$")
_MAX_RESULT_BODY_BYTES = 128 * 1024
_RUN_TITLE_PREFIX = "CodeGuard verification: "


class FixCandidateRequest(BaseModel):
    repository_id: str = Field(..., pattern=r"^[1-9][0-9]{0,19}$")
    pull_number: int = Field(..., gt=0, strict=True)
    file_path: str = Field(..., min_length=1, max_length=1024)
    finding: dict[str, Any]


@router.get("/findings")
def list_selectable_findings(
    repository_id: str = Query(..., pattern=r"^[1-9][0-9]{0,19}$"),
    pull_number: int = Query(..., gt=0),
    head_sha: str = Query(..., min_length=40, max_length=64),
    user_id: str = Depends(require_authenticated_user),
):
    if not _SHA.fullmatch(head_sha):
        raise HTTPException(status_code=422, detail="head_sha must be a commit SHA.")
    findings = get_linked_github_findings(
        user_id=user_id,
        repository_id=repository_id,
        pull_number=pull_number,
        head_sha=head_sha.lower(),
    )
    public_fields = (
        "id", "review_id", "repository_id", "pull_number", "head_sha",
        "file_path", "title", "description", "severity", "category",
        "line", "end_line", "column", "end_column", "rule_id", "source",
    )
    return {
        "findings": [
            {key: finding[key] for key in public_fields if key in finding}
            for finding in findings
        ]
    }


class StaleWorkflowAttempt(RuntimeError):
    """A signed callback belongs to an older retry attempt."""


def _client_for_repository(repository_id: int, permissions: dict[str, str]) -> GitHubClient:
    token = get_installation_token(permissions, [repository_id])
    return GitHubClient(token=token)


def _current_pr_identity(
    client: GitHubClient,
    owner: str,
    repo: str,
    pull_number: int,
    repository_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    pull_request = client.get_pull_request(owner, repo, pull_number)
    if pull_request.get("state") != "open":
        raise HTTPException(status_code=409, detail="The pull request is not open.")
    base = pull_request.get("base")
    head = pull_request.get("head")
    base_repo = base.get("repo", {}) if isinstance(base, dict) else {}
    if str(base_repo.get("id", "")) != repository_id:
        raise HTTPException(status_code=409, detail="The pull request repository does not match.")
    base_sha = base.get("sha") if isinstance(base, dict) else None
    head_sha = head.get("sha") if isinstance(head, dict) else None
    if (
        not isinstance(base_sha, str)
        or not _SHA.fullmatch(base_sha)
        or not isinstance(head_sha, str)
        or not _SHA.fullmatch(head_sha)
    ):
        raise HTTPException(status_code=502, detail="GitHub returned invalid pull request commits.")
    return pull_request, {"base_sha": base_sha.lower(), "head_sha": head_sha.lower()}


@router.post("/candidates", status_code=202)
def create_fix_candidate(
    body: FixCandidateRequest,
    user_id: str = Depends(require_authenticated_user),
):
    repository = next(
        (
            item
            for item in get_linked_github_repositories(user_id)
            if str(item.get("repository_id")) == body.repository_id
        ),
        None,
    )
    if repository is None:
        raise HTTPException(status_code=404, detail="Linked repository not found.")
    full_name = repository.get("full_name")
    if not isinstance(full_name, str) or full_name.count("/") != 1:
        raise HTTPException(status_code=409, detail="Linked repository identity is invalid.")
    owner, repo = full_name.split("/", 1)

    try:
        client = _client_for_repository(
            int(body.repository_id),
            {
                "metadata": "read",
                "contents": "read",
                "pull_requests": "write",
                "actions": "write",
            },
        )
        _, commits = _current_pr_identity(
            client,
            owner,
            repo,
            body.pull_number,
            body.repository_id,
        )
        selected_finding = get_linked_github_finding(
            user_id=user_id,
            repository_id=body.repository_id,
            pull_number=body.pull_number,
            head_sha=commits["head_sha"],
            file_path=body.file_path,
            selected_finding=body.finding,
        )
        if selected_finding is None:
            raise HTTPException(
                status_code=404,
                detail="Selected finding was not persisted for the current PR head.",
            )

        changed_file = next(
            (
                item
                for item in client.get_pull_request_files(owner, repo, body.pull_number)
                if item.get("filename") == body.file_path
            ),
            None,
        )
        if not isinstance(changed_file, dict) or changed_file.get("status") == "removed":
            raise HTTPException(status_code=409, detail="Selected file is not in the current PR diff.")
        changed_lines = parse_changed_lines(changed_file.get("patch"))
        language = detect_language_from_path(body.file_path)
        if language is None:
            raise HTTPException(status_code=422, detail="Selected file type is not supported.")
        source = client.get_file_content(
            owner,
            repo,
            body.file_path,
            commits["head_sha"],
        )
        if source is None:
            raise HTTPException(status_code=422, detail="Selected PR file is unavailable as text.")

        finding_id = str(selected_finding.get("id", ""))
        fix = auto_fix_finding(
            source,
            language,
            selected_finding,
            body.file_path,
            finding_id or uuid4().hex,
        )
        if (
            not fix.get("ai_available")
            or fix.get("fixed_code") == source
            or fix.get("syntax_valid") is not True
        ):
            raise HTTPException(
                status_code=422,
                detail="The selected finding did not produce a valid changed proposal.",
            )

        line = selected_finding.get("line")
        if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
            raise HTTPException(status_code=422, detail="Selected finding has no valid source line.")
        try:
            patch, suggestion = build_suggested_change(
                path=body.file_path,
                source=source,
                fix=fix,
                finding_line=line,
                changed_lines=changed_lines,
            )
        except InvalidSuggestedChange as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        candidate_id = f"candidate-{uuid4().hex}"
        suggestion["body"] = suggested_change_body(
            candidate_id,
            suggestion["replacement"],
        )
        workflow = client.get_workflow()
        workflow_id = workflow.get("id")
        if (
            workflow.get("state") != "active"
            or isinstance(workflow_id, bool)
            or not isinstance(workflow_id, int)
            or workflow_id <= 0
        ):
            raise HTTPException(
                status_code=409,
                detail="The CodeGuard verification workflow is not active in this repository.",
            )
        repository_data = client.get_repository(owner, repo)
        default_branch = repository_data.get("default_branch")
        if not isinstance(default_branch, str) or not default_branch:
            raise HTTPException(status_code=502, detail="GitHub returned no default branch.")

        identity = CandidateIdentity(
            repository_id=body.repository_id,
            pull_number=body.pull_number,
            base_sha=commits["base_sha"],
            head_sha=commits["head_sha"],
            candidate_id=candidate_id,
            patch_sha256=patch_sha256(patch),
        )
        store = FirestoreCandidateStore()
        create_candidate(
            identity,
            patch,
            store,
            metadata={
                "full_name": full_name,
                "workflow_id": workflow_id,
                "workflow_file": VERIFICATION_WORKFLOW_FILE,
                "default_branch": default_branch,
                "suggestion": suggestion,
            },
        )
        mark_pending_verification(candidate_id, store)
        inputs = {
            "candidate_id": candidate_id,
            "repository_id": body.repository_id,
            "pull_number": str(body.pull_number),
            "base_sha": commits["base_sha"],
            "head_sha": commits["head_sha"],
            "patch_sha256": identity.patch_sha256,
            "patch_base64": base64.b64encode(patch.encode("utf-8")).decode("ascii"),
        }
        try:
            client.dispatch_workflow(
                owner,
                repo,
                VERIFICATION_WORKFLOW_FILE,
                default_branch,
                inputs,
            )
        except GitHubAPIError:
            mark_candidate_verification_error(
                candidate_id,
                "workflow_dispatch_failed",
                store,
            )
            logger.error("Verification dispatch failed for candidate %s.", candidate_id)
            raise HTTPException(
                status_code=502,
                detail="Could not start the repository verification workflow.",
            )
        return {
            "candidate_id": candidate_id,
            "status": CandidateState.PENDING_VERIFICATION.value,
            "patch_sha256": identity.patch_sha256,
        }
    except HTTPException:
        raise
    except GitHubAPIError as exc:
        logger.warning(
            "GitHub API request failed while creating a candidate (error type %s).",
            type(exc).__name__,
        )
        raise HTTPException(status_code=502, detail="GitHub could not create the fix candidate.") from exc
    except (RuntimeError, ValueError, InvalidCandidateIdentity) as exc:
        logger.warning(
            "Fix candidate setup failed (error type %s).",
            type(exc).__name__,
        )
        raise HTTPException(status_code=503, detail="Fix candidate creation is unavailable.") from exc


def _validated_workflow_run(
    candidate: dict[str, Any],
    result: dict[str, Any],
    client: GitHubClient,
    owner: str,
    repo: str,
) -> dict[str, Any]:
    run_id = result.get("workflow_run_id")
    attempt = result.get("workflow_attempt")
    if isinstance(run_id, str) and run_id.isdigit():
        run_id = int(run_id)
    if (
        isinstance(run_id, bool)
        or not isinstance(run_id, int)
        or run_id <= 0
        or isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or attempt <= 0
    ):
        raise HTTPException(status_code=422, detail="Workflow run identity is invalid.")
    run = client.get_workflow_run_attempt(owner, repo, run_id, attempt)
    latest_run = client.get_workflow_run(owner, repo, run_id)
    latest_attempt = latest_run.get("run_attempt")
    if isinstance(latest_attempt, int) and latest_attempt > attempt:
        raise StaleWorkflowAttempt("A newer workflow attempt exists.")
    expected_title = f"{_RUN_TITLE_PREFIX}{candidate['candidate_id']}"
    repository = run.get("repository")
    if (
        not isinstance(repository, dict)
        or str(repository.get("id", "")) != str(candidate["repository_id"])
        or run.get("workflow_id") != candidate.get("workflow_id")
        or run.get("event") != "workflow_dispatch"
        or run.get("status") != "completed"
        or run.get("conclusion") != result.get("conclusion")
        or run.get("run_attempt") != attempt
        or run.get("head_branch") != candidate.get("default_branch")
        or run.get("display_title") != expected_title
        or isinstance(latest_attempt, bool)
        or not isinstance(latest_attempt, int)
        or latest_attempt != attempt
        or latest_run.get("status") != "completed"
        or latest_run.get("conclusion") != result.get("conclusion")
        or latest_run.get("workflow_id") != candidate.get("workflow_id")
    ):
        raise HTTPException(status_code=409, detail="Workflow run identity does not match the candidate.")
    return run


def _remove_stale_candidate_comment(
    client: GitHubClient,
    owner: str,
    repo: str,
    pull_number: int,
    candidate_id: str,
) -> None:
    marker = f"<!-- codeguard-candidate:{candidate_id} -->"
    comment = next(
        (
            item
            for item in client.get_pull_request_review_comments(
                owner,
                repo,
                pull_number,
            )
            if marker in str(item.get("body", ""))
        ),
        None,
    )
    if not isinstance(comment, dict):
        return
    review_id = comment.get("pull_request_review_id")
    if isinstance(review_id, int) and not isinstance(review_id, bool):
        client.delete_pull_request_review(owner, repo, pull_number, review_id)
        return
    comment_id = comment.get("id")
    if isinstance(comment_id, int) and not isinstance(comment_id, bool):
        client.delete_pull_request_review_comment(owner, repo, comment_id)


def _publish_verified_candidate(
    candidate: dict[str, Any],
    client: GitHubClient,
    owner: str,
    repo: str,
    store: FirestoreCandidateStore,
) -> dict[str, Any]:
    candidate_id = candidate["candidate_id"]
    marker = f"<!-- codeguard-candidate:{candidate_id} -->"
    claim_id = uuid4().hex
    now = datetime.now(timezone.utc)
    try:
        claimed = store.claim_publication(
            candidate_id,
            claim_id,
            now,
            now + timedelta(minutes=5),
        )
    except CandidateStateConflict:
        latest = store.get(candidate_id)
        if latest and latest.get("status") in {
            CandidateState.PASSED.value,
            CandidateState.PUBLISHED.value,
        }:
            return latest
        raise
    if claimed.get("status") == CandidateState.PUBLISHED.value:
        return claimed
    try:
        try:
            _, fresh_commits = _current_pr_identity(
                client,
                owner,
                repo,
                candidate["pull_number"],
                candidate["repository_id"],
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            fresh_commits = {}
        if (
            fresh_commits.get("base_sha") != candidate["base_sha"]
            or fresh_commits.get("head_sha") != candidate["head_sha"]
        ):
            _remove_stale_candidate_comment(
                client,
                owner,
                repo,
                candidate["pull_number"],
                candidate_id,
            )
            store.release_publication(
                candidate_id,
                claim_id,
                "stale_before_publication",
                datetime.now(timezone.utc),
            )
            return discard_passed_candidate(
                candidate_id,
                "stale_before_publication",
                store,
            )

        existing = next(
            (
                item
                for item in client.get_pull_request_review_comments(
                    owner,
                    repo,
                    candidate["pull_number"],
                )
                if marker in str(item.get("body", ""))
            ),
            None,
        )
        if existing is None:
            suggestion = candidate.get("suggestion")
            if not isinstance(suggestion, dict):
                raise CandidateStateConflict("Stored suggestion metadata is unavailable.")
            comment = {
                "path": suggestion["path"],
                "line": suggestion["line"],
                "side": "RIGHT",
                "body": suggestion["body"],
            }
            if suggestion["start_line"] != suggestion["line"]:
                comment["start_line"] = suggestion["start_line"]
                comment["start_side"] = "RIGHT"
            review = client.create_pull_request_review(
                owner,
                repo,
                candidate["pull_number"],
                candidate["head_sha"],
                [comment],
                "CodeGuard AI fix candidate verified by repository CI.",
            )
            existing = next(
                (
                    item
                    for item in client.get_pull_request_review_comments(
                        owner,
                        repo,
                        candidate["pull_number"],
                    )
                    if marker in str(item.get("body", ""))
                ),
                None,
            )
            review_id = review.get("id")
        else:
            review_id = existing.get("pull_request_review_id")

        try:
            _, fresh_commits = _current_pr_identity(
                client,
                owner,
                repo,
                candidate["pull_number"],
                candidate["repository_id"],
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            fresh_commits = {}
        if (
            fresh_commits.get("base_sha") != candidate["base_sha"]
            or fresh_commits.get("head_sha") != candidate["head_sha"]
        ):
            if isinstance(review_id, int) and not isinstance(review_id, bool):
                client.delete_pull_request_review(
                    owner,
                    repo,
                    candidate["pull_number"],
                    review_id,
                )
            elif isinstance(existing, dict) and isinstance(existing.get("id"), int):
                client.delete_pull_request_review_comment(
                    owner,
                    repo,
                    existing["id"],
                )
            store.release_publication(
                candidate_id,
                claim_id,
                "stale_before_publication",
                datetime.now(timezone.utc),
            )
            return discard_passed_candidate(
                candidate_id,
                "stale_before_publication",
                store,
            )
        update = {
            "published_comment_id": (
                str(existing["id"])
                if isinstance(existing, dict) and existing.get("id") is not None
                else None
            ),
            "published_review_id": str(review_id) if review_id is not None else None,
            "published_at": datetime.now(timezone.utc),
        }
        return store.finish_publication(candidate_id, claim_id, update)
    except Exception as exc:
        store.release_publication(
            candidate_id,
            claim_id,
            "github_suggestion_publish_failed",
            datetime.now(timezone.utc),
        )
        raise


@router.post("/candidates/{candidate_id}/results")
async def receive_verification_result(
    candidate_id: str,
    request: Request,
):
    secret = os.getenv("CODEGUARD_VERIFICATION_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Verification result intake is not configured.")
    body_buffer = bytearray()
    async for chunk in request.stream():
        if len(body_buffer) + len(chunk) > _MAX_RESULT_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Verification result is too large.")
        body_buffer.extend(chunk)
    raw_body = bytes(body_buffer)
    signature = request.headers.get("X-CodeGuard-Signature", "").strip()
    try:
        result = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid verification result JSON.") from exc
    if not isinstance(result, dict):
        raise HTTPException(status_code=422, detail="Verification result must be an object.")
    try:
        expected = sign_verification_result(result, secret)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Verification result is invalid.") from exc
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="Invalid verification result signature.")
    if result.get("candidate_id") != candidate_id:
        raise HTTPException(status_code=422, detail="Candidate identity does not match the URL.")

    store = FirestoreCandidateStore()
    candidate = store.get(candidate_id)
    if candidate is None:
        raise HTTPException(status_code=404, detail="Verification candidate not found.")
    full_name = candidate.get("full_name")
    if not isinstance(full_name, str) or full_name.count("/") != 1:
        raise HTTPException(status_code=409, detail="Stored repository identity is invalid.")
    owner, repo = full_name.split("/", 1)
    try:
        client = _client_for_repository(
            int(candidate["repository_id"]),
            {
                "metadata": "read",
                "actions": "read",
                "pull_requests": "read",
            },
        )
        try:
            _validated_workflow_run(candidate, result, client, owner, repo)
        except StaleWorkflowAttempt as exc:
            raise HTTPException(
                status_code=409,
                detail="A newer workflow attempt is being verified.",
            ) from exc
        except HTTPException:
            if candidate.get("status") == CandidateState.PENDING_VERIFICATION.value:
                logger.warning(
                    "Workflow identity mismatch for candidate %s.",
                    candidate_id,
                )
                mark_candidate_verification_error(
                    candidate_id,
                    "workflow_run_identity_mismatch",
                    store,
                )
                return {
                    "candidate_id": candidate_id,
                    "status": CandidateState.VERIFICATION_ERROR.value,
                    "failure_metadata": {
                        "reason": "workflow_run_identity_mismatch",
                    },
                }
            raise
        _, current_commits = _current_pr_identity(
            client,
            owner,
            repo,
            candidate["pull_number"],
            candidate["repository_id"],
        )
        normalized_result = dict(result)
        for field in (
            "repository_id", "pull_number", "base_sha", "head_sha", "patch_sha256",
        ):
            if field not in normalized_result:
                normalized_result[field] = candidate[field]
        normalized_signature = sign_verification_result(normalized_result, secret)
        processed = process_verification_result(
            candidate_id,
            normalized_result,
            normalized_signature,
            secret,
            store,
            current_base_sha=current_commits["base_sha"],
            current_head_sha=current_commits["head_sha"],
        )
        if processed.get("status") == CandidateState.PASSED.value:
            publish_client = _client_for_repository(
                int(candidate["repository_id"]),
                {"metadata": "read", "pull_requests": "write"},
            )
            processed = _publish_verified_candidate(
                processed,
                publish_client,
                owner,
                repo,
                store,
            )
        return {
            "candidate_id": candidate_id,
            "status": processed["status"],
            "failure_reason": (
                processed.get("failure_metadata", {}).get("reason")
                if processed.get("failure_metadata")
                else None
            ),
        }
    except HTTPException:
        raise
    except CandidateStateConflict as exc:
        logger.info("Candidate result conflict for %s.", candidate_id)
        raise HTTPException(status_code=409, detail="Candidate result conflicts with its current state.") from exc
    except GitHubAPIError as exc:
        logger.warning(
            "GitHub verification lookup failed for candidate %s (error type %s).",
            candidate_id,
            type(exc).__name__,
        )
        raise HTTPException(status_code=502, detail="Could not validate the GitHub workflow result.") from exc
    except (RuntimeError, ValueError, InvalidCandidateIdentity) as exc:
        logger.warning(
            "Verification result processing failed for candidate %s (error type %s).",
            candidate_id,
            type(exc).__name__,
        )
        raise HTTPException(status_code=503, detail="Could not process the verification result.") from exc
