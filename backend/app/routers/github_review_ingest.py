"""Authenticated ingestion for findings from the trusted PR review workflow."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.services.firebase_service import record_github_review_findings

router = APIRouter(prefix="/api/internal/github", tags=["internal-github"])
_REPOSITORY_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[a-fA-F0-9]{40,64}$")


def _parse_reviewed_at(value: Any) -> datetime:
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail="reviewed_at must be an ISO timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="reviewed_at must be an ISO timestamp.") from exc
    if parsed.tzinfo is None:
        raise HTTPException(status_code=422, detail="reviewed_at must include a timezone.")
    return parsed.astimezone(timezone.utc)


@router.post("/review-findings")
async def ingest_review_findings(
    request: Request,
):
    secret = os.getenv("CODEGUARD_REVIEW_INGEST_SECRET", "").encode("utf-8")
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Review-finding ingestion is not configured.",
        )

    signature = request.headers.get("X-CodeGuard-Signature", "").strip()
    raw_body = await request.body()
    expected_signature = "sha256=" + hmac.new(
        secret,
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, expected_signature):
        raise HTTPException(status_code=401, detail="Invalid review-ingestion signature.")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Payload must be an object.")

    repository_id = payload.get("repository_id")
    full_name = payload.get("full_name")
    review_id = payload.get("review_id")
    pull_number = payload.get("pull_number")
    head_sha = payload.get("head_sha")
    findings = payload.get("findings")
    if not isinstance(repository_id, (int, str)) or not str(repository_id).strip():
        raise HTTPException(status_code=422, detail="repository_id is required.")
    if not isinstance(full_name, str) or not _REPOSITORY_NAME.fullmatch(full_name):
        raise HTTPException(status_code=422, detail="full_name must use owner/repository format.")
    if not isinstance(review_id, str) or not review_id.strip() or len(review_id) > 200:
        raise HTTPException(status_code=422, detail="review_id is invalid.")
    if isinstance(pull_number, bool) or not isinstance(pull_number, int) or pull_number <= 0:
        raise HTTPException(status_code=422, detail="pull_number must be positive.")
    if not isinstance(head_sha, str) or not _SHA.fullmatch(head_sha):
        raise HTTPException(status_code=422, detail="head_sha must be a commit SHA.")
    if not isinstance(findings, list) or len(findings) > 5000:
        raise HTTPException(status_code=422, detail="findings must be a list of at most 5000 items.")
    if any(not isinstance(finding, dict) for finding in findings):
        raise HTTPException(status_code=422, detail="Each finding must be an object.")

    stored_count = record_github_review_findings(
        repository_id=str(repository_id),
        full_name=full_name,
        review_id=review_id.strip(),
        reviewed_at=_parse_reviewed_at(payload.get("reviewed_at")),
        pull_number=pull_number,
        head_sha=head_sha.lower(),
        findings=findings,
    )
    return {"stored_findings": stored_count}
