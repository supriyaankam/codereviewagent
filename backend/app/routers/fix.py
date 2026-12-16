"""
POST /api/fix/code    — fix raw code submitted as JSON
POST /api/fix/upload  — fix one or more uploaded files (single file or ZIP)

Both endpoints:
  1. Run static analysis on each file
  2. Pass code + issues to the AI auto-fixer
  3. Return reviewable structured proposals; fixed downloads require user acceptance
"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request, UploadFile, File, Form
from firebase_admin import auth as firebase_auth
from pydantic import BaseModel, Field, ValidationError
from typing import Any, Optional

from app.auth import require_authenticated_user
from app.analyzers.language_analyzer import (
    canonical_language,
    detect_source_language,
    source_parser_status,
)
from app.services.code_analyzer import analyze_code
from app.services.auto_fix_service import (
    auto_fix_code,
    auto_fix_multiple,
    calculate_change_hunks,
    compare_static_findings,
    unused_static_findings,
    validation_retry_feedback,
)
from app.services.firebase_service import firebase_available, get_team_standards_for_user
from app.services.upload_service import (
    MAX_FILE_BYTES,
    MAX_ZIP_BYTES,
    read_single_file,
    read_zip_archive,
)
from app.services import project_upload_service
from app.services.project_upload_service import ProjectUploadError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/fix", tags=["auto-fix"])


require_project_upload_user = require_authenticated_user


def _language_mismatch(language: str, code: str) -> str | None:
    selected_language = canonical_language(language)
    detection = detect_source_language(code)
    detected_language = detection.get("detected_language")
    candidates = {
        canonical_language(candidate)
        for candidate in detection.get("candidates", [])
    }
    if detection.get("status") == "detected":
        if canonical_language(detected_language or "") != selected_language:
            return str(detected_language or "unknown")
    elif detection.get("status") == "ambiguous" and selected_language not in candidates:
        return " or ".join(str(candidate) for candidate in detection.get("candidates", []))
    return None


def _upload_error(exc: ProjectUploadError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


async def _read_limited_json(request: Request, maximum_bytes: int) -> object:
    content = bytearray()
    async for request_chunk in request.stream():
        if len(content) + len(request_chunk) > maximum_bytes:
            limit = (
                f"{maximum_bytes // 1024} KiB"
                if maximum_bytes < 1024 * 1024
                else f"{maximum_bytes // (1024 * 1024)} MiB"
            )
            raise HTTPException(
                status_code=413,
                detail=f"Request metadata exceeds the {limit} limit.",
            )
        content.extend(request_chunk)
    try:
        return json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Request body must be valid JSON.") from exc


class ProjectUploadFile(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)
    size: int = Field(..., ge=0, strict=True)


class ProjectUploadCreate(BaseModel):
    name: str = Field(default="project", max_length=200)
    files: list[ProjectUploadFile] = Field(..., min_length=1, max_length=project_upload_service.MAX_PROJECT_FILES)


class ProjectAnalyzeRequest(BaseModel):
    file_indices: list[int] = Field(..., min_length=1, max_length=project_upload_service.MAX_ANALYSIS_FILES)
    reset: bool = False
    selected_file_indices: list[int] | None = Field(
        default=None,
        min_length=1,
        max_length=project_upload_service.MAX_ANALYSIS_FILES,
    )


class ProjectFixSuggestionRequest(BaseModel):
    file_index: int = Field(..., ge=0)
    issue_index: int = Field(..., ge=0)


class ProjectFixApplyRequest(BaseModel):
    allow_validation_override: bool = False


@router.post("/project-uploads/archive", status_code=201)
async def upload_project_archive(
    file: UploadFile = File(...),
    user_id: str = Depends(require_project_upload_user),
):
    filename = file.filename or "project.zip"
    if not filename.lower().endswith(".zip"):
        raise HTTPException(status_code=422, detail="Choose a ZIP project archive.")
    if file.size is not None and file.size > MAX_ZIP_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"ZIP file exceeds the {MAX_ZIP_BYTES // (1024 * 1024)} MB upload limit.",
        )
    await file.seek(0)
    try:
        return await asyncio.to_thread(
            project_upload_service.create_upload_from_archive_file,
            user_id,
            filename,
            file.file,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads", status_code=201)
async def create_project_upload(
    request: Request,
    user_id: str = Depends(require_project_upload_user),
):
    payload = await _read_limited_json(request, 4 * 1024 * 1024)
    try:
        body = ProjectUploadCreate.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False)) from exc
    try:
        return await asyncio.to_thread(
            project_upload_service.create_upload,
            user_id,
            body.name,
            [file.model_dump() for file in body.files],
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.get("/project-uploads/{upload_id}")
def get_project_upload(
    upload_id: str,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return project_upload_service.upload_status(upload_id, user_id)
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.put("/project-uploads/{upload_id}/files/{file_index}/chunks/{chunk_index}")
async def put_project_upload_chunk(
    upload_id: str,
    file_index: int,
    chunk_index: int,
    request: Request,
    chunk_sha256: str = Header(..., alias="X-Chunk-SHA256"),
    user_id: str = Depends(require_project_upload_user),
):
    data = bytearray()
    maximum_chunk_bytes = project_upload_service.chunk_bytes()
    async for request_chunk in request.stream():
        if len(data) + len(request_chunk) > maximum_chunk_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Chunk exceeds the configured {maximum_chunk_bytes // (1024 * 1024)} MB chunk limit.",
            )
        data.extend(request_chunk)
    try:
        return await asyncio.to_thread(
            project_upload_service.save_chunk,
            upload_id,
            user_id,
            file_index,
            chunk_index,
            bytes(data),
            chunk_sha256,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads/{upload_id}/complete")
def complete_project_upload(
    upload_id: str,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return project_upload_service.complete_upload(upload_id, user_id)
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.get("/project-uploads/{upload_id}/files")
def list_project_upload_files(
    upload_id: str,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return project_upload_service.project_files(upload_id, user_id)
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads/{upload_id}/analyze")
async def analyze_project_upload(
    upload_id: str,
    request: Request,
    user_id: str = Depends(require_project_upload_user),
):
    payload = await _read_limited_json(request, 64 * 1024)
    try:
        body = ProjectAnalyzeRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False)) from exc
    try:
        return await asyncio.to_thread(
            project_upload_service.analyze_project_files,
            upload_id,
            user_id,
            body.file_indices,
            body.reset,
            body.selected_file_indices,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.get("/project-uploads/{upload_id}/quality-score")
async def project_quality_score(
    upload_id: str,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return await asyncio.to_thread(
            project_upload_service.project_quality_score,
            upload_id,
            user_id,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads/{upload_id}/fix-suggestions")
async def create_project_fix_suggestion(
    upload_id: str,
    body: ProjectFixSuggestionRequest,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return await asyncio.to_thread(
            project_upload_service.create_fix_suggestion,
            upload_id,
            user_id,
            body.file_index,
            body.issue_index,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads/{upload_id}/fix-suggestions/{proposal_id}/apply")
async def apply_project_fix_suggestion(
    upload_id: str,
    proposal_id: str,
    body: ProjectFixApplyRequest | None = None,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return await asyncio.to_thread(
            project_upload_service.apply_fix_suggestion,
            upload_id,
            user_id,
            proposal_id,
            body.allow_validation_override if body else False,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads/{upload_id}/fix-suggestions/{proposal_id}/reject")
async def reject_project_fix_suggestion(
    upload_id: str,
    proposal_id: str,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return await asyncio.to_thread(
            project_upload_service.reject_fix_suggestion,
            upload_id,
            user_id,
            proposal_id,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


@router.post("/project-uploads/{upload_id}/restore/{backup_id}")
async def restore_project_backup(
    upload_id: str,
    backup_id: str,
    user_id: str = Depends(require_project_upload_user),
):
    try:
        return await asyncio.to_thread(
            project_upload_service.restore_project_backup,
            upload_id,
            user_id,
            backup_id,
        )
    except ProjectUploadError as exc:
        raise _upload_error(exc) from exc


# ── Schemas ───────────────────────────────────────────────────────────────────

class CodeFixRequest(BaseModel):
    code:     str      = Field(..., min_length=1, max_length=14_000)
    language: str      = Field(..., min_length=1, max_length=60)
    filename: Optional[str] = Field(default="code.py")


class CodeFixValidationRequest(BaseModel):
    original_code: str = Field(..., min_length=1, max_length=14_000)
    proposed_code: str = Field(..., min_length=1, max_length=14_000)
    language: str = Field(..., min_length=1, max_length=60)


class IssueItem(BaseModel):
    line:           int = 0
    severity:       str = ""
    category:       str = ""
    title:          str = ""
    description:    str = ""
    recommendation: str = ""


class ChangeItem(BaseModel):
    line:     int = 0
    original: str = ""
    fixed:    str = ""
    reason:   str = ""


class CodeFixResponse(BaseModel):
    filename:      str
    language:      str
    original_code: str
    fixed_code:    str
    issues:        list[IssueItem] = Field(default_factory=list)
    changes:       list[ChangeItem] = Field(default_factory=list)
    change_count:  int = 0
    validation:    dict[str, Any] = Field(default_factory=dict)
    summary:       str = ""
    issues_found:  int = 0
    ai_available:  bool
    provider: Optional[str] = None
    error:         Optional[str] = None
    proposal_status: str = "unavailable"


# ── POST /api/fix/code — JSON body ────────────────────────────────────────────

@router.post("/code", response_model=CodeFixResponse)
def fix_code_route(
    body: CodeFixRequest,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """
    Accept raw source code as JSON, run analysis, auto-fix, return fixed code.
    Only parser-supported languages are sent through the Auto-Fix provider.
    """
    logger.info(
        "[fix/code] request_mode=bulk language=%s code_chars=%d",
        body.language,
        len(body.code),
    )
    # Step 1: run all static checks available for the selected language.
    team_standards = []
    if firebase_available():
        try:
            team_standards = [
                standard for standard in get_team_standards_for_user(authenticated_user)
                if standard.get("enabled", True)
            ]
        except Exception:
            logger.exception("Could not load team standards for AutoFix analysis.")
    original_source = body.code
    if not original_source.strip():
        message = "No source code was provided; no fix was generated."
        return CodeFixResponse(
            filename=body.filename or f"code.{body.language.lower()}",
            language=body.language,
            original_code=original_source,
            fixed_code=original_source,
            validation={
                "supported": False,
                "passed": None,
                "status": "no_changes",
                "message": message,
            },
            summary=message,
            ai_available=False,
            proposal_status="unchanged",
        )
    if canonical_language(body.language) is None or source_parser_status(
        body.language,
        original_source,
    ) is None:
        message = f"No parser-backed Auto-Fix validation is configured for {body.language}."
        return CodeFixResponse(
            filename=body.filename or "code",
            language=body.language,
            original_code=original_source,
            fixed_code=original_source,
            validation={
                "supported": False,
                "passed": None,
                "status": "unsupported",
                "message": message,
            },
            summary=message,
            ai_available=False,
            error=message,
            proposal_status="unsupported",
        )
    mismatched_language = _language_mismatch(body.language, original_source)
    if mismatched_language:
        message = (
            f"The selected language is {body.language}, but the source is detected as "
            f"{mismatched_language}. No proposal was generated."
        )
        return CodeFixResponse(
            filename=body.filename or f"code.{body.language.lower()}",
            language=body.language,
            original_code=original_source,
            fixed_code=original_source,
            validation={
                "supported": False,
                "passed": None,
                "status": "language_mismatch",
                "message": message,
            },
            summary=message,
            ai_available=False,
            error=message,
            proposal_status="language_mismatch",
        )
    analysis = analyze_code(
        language=body.language,
        code=original_source,
        team_standards=team_standards,
    )
    issues   = analysis.get("issues", [])
    logger.info(
        "[fix/code] request_mode=bulk language=%s analysis_complete=true findings_received=%d",
        body.language,
        len(issues),
    )

    # Step 2: request a same-language proposal for parser-supported input.
    result = auto_fix_code(
        code=original_source,
        language=body.language,
        issues=issues,
        filename=body.filename or f"code.{body.language.lower()}",
    )
    proposed_source = result["fixed_code"]
    changes = calculate_change_hunks(original_source, proposed_source)
    if proposed_source == original_source:
        proposed_analysis = analysis
    else:
        proposed_analysis = analyze_code(
            language=body.language,
            code=proposed_source,
            team_standards=team_standards,
        )
    validation = _validate_fix_proposal(analysis, proposed_analysis)
    if (
        proposed_source != original_source
        and validation["status"] == "failed"
        and (
            validation.get("introduced_unused_findings", 0)
            or validation.get("unresolved_unused_findings", 0)
        )
    ):
        feedback = validation_retry_feedback(
            unused_static_findings(proposed_analysis.get("issues", []))
        )
        if feedback:
            logger.info(
                "[fix/code] request_mode=validation_retry retrying=true unused_findings=%d",
                len(unused_static_findings(proposed_analysis.get("issues", []))),
            )
            retry_result = auto_fix_code(
                code=original_source,
                language=body.language,
                issues=issues,
                filename=body.filename or f"code.{body.language.lower()}",
                request_mode="validation_retry",
                validation_feedback=feedback,
            )
            retry_source = retry_result.get("fixed_code", original_source)
            if retry_result.get("ai_available") and retry_source != original_source:
                retry_analysis = analyze_code(
                    language=body.language,
                    code=retry_source,
                    team_standards=team_standards,
                )
                retry_validation = _validate_fix_proposal(analysis, retry_analysis)
                if retry_validation["status"] == "passed":
                    result = retry_result
                    proposed_source = retry_source
                    changes = calculate_change_hunks(original_source, retry_source)
                    proposed_analysis = retry_analysis
                    validation = retry_validation
                elif retry_validation["status"] == "failed":
                    validation = retry_validation
                    proposed_analysis = retry_analysis
    if proposed_source != original_source and validation["status"] == "failed":
        proposed_source = original_source
        changes = []
        result.update(
            fixed_code=original_source,
            changes=[],
            change_count=0,
            summary=(
                f"The proposal was rejected by static validation. "
                f"{validation['message']} The original source was preserved."
            ),
            error=validation["message"],
            proposal_status="rejected",
        )
    elif proposed_source != original_source and validation["status"] == "unverified":
        result["summary"] = (
            "A code proposal was generated, but static analysis could not verify it. "
            "Review it carefully before use."
        )
        result["proposal_status"] = "inconclusive"
    elif proposed_source != original_source and validation["status"] == "passed":
        result["proposal_status"] = "verified"
        result["summary"] = (
            "Available independent static checks passed. Review the proposed source "
            "before using it."
        )
    logger.info(
        "[fix/code] request_mode=bulk language=%s ai_available=%s "
        "final_source_differs=%s findings_received=%d",
        body.language,
        result.get("ai_available", False),
        proposed_source != original_source,
        len(issues),
    )

    return CodeFixResponse(
        filename=body.filename or f"code.{body.language.lower()}",
        language=body.language,
        original_code=original_source,
        fixed_code=proposed_source,
        issues=[IssueItem(**{k: i.get(k, "") for k in IssueItem.model_fields}) for i in issues],
        changes=[ChangeItem(**c) for c in changes],
        change_count=len(changes),
        validation=validation,
        summary=result.get("summary", ""),
        issues_found=len(issues),
        ai_available=result["ai_available"],
        provider=result.get("provider"),
        error=result.get("error"),
        proposal_status=result.get("proposal_status", "unavailable"),
    )


@router.post("/code/validate")
def validate_modified_fix_route(
    body: CodeFixValidationRequest,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Revalidate a user-edited proposal before it can be accepted or downloaded."""
    language = canonical_language(body.language)
    if language is None:
        return {
            "proposal_status": "unsupported",
            "validation": {
                "supported": False,
                "passed": None,
                "status": "unsupported",
                "message": f"No parser-backed validation is configured for {body.language}.",
            },
        }
    mismatched_language = _language_mismatch(body.language, body.original_code)
    if mismatched_language:
        message = (
            f"The selected language is {body.language}, but the source is detected as "
            f"{mismatched_language}."
        )
        return {
            "proposal_status": "language_mismatch",
            "validation": {
                "supported": False,
                "passed": None,
                "status": "language_mismatch",
                "message": message,
            },
        }
    if not body.proposed_code.strip():
        return {
            "proposal_status": "rejected",
            "validation": {
                "supported": True,
                "passed": False,
                "status": "failed",
                "message": "A modified source proposal cannot be empty.",
            },
        }

    original_parser_status = source_parser_status(language, body.original_code)
    proposed_parser_status = source_parser_status(language, body.proposed_code)
    if original_parser_status is None or proposed_parser_status is None:
        return {
            "proposal_status": "inconclusive",
            "validation": {
                "supported": False,
                "passed": None,
                "status": "unverified",
                "message": f"Parser validation is unavailable for {body.language}.",
            },
        }
    if proposed_parser_status is False:
        return {
            "proposal_status": "rejected",
            "validation": {
                "supported": True,
                "passed": False,
                "status": "failed",
                "message": f"The modified {body.language} source has syntax errors.",
            },
        }
    if body.original_code == body.proposed_code:
        return {
            "proposal_status": "unchanged",
            "validation": {
                "supported": True,
                "passed": None,
                "status": "no_changes",
                "message": "The modified source is identical to the original.",
            },
        }

    team_standards = []
    if firebase_available():
        try:
            team_standards = [
                standard for standard in get_team_standards_for_user(authenticated_user)
                if standard.get("enabled", True)
            ]
        except Exception:
            logger.exception("Could not load team standards for AutoFix revalidation.")

    before = analyze_code(
        language=language,
        code=body.original_code,
        team_standards=team_standards,
    )
    after = analyze_code(
        language=language,
        code=body.proposed_code,
        team_standards=team_standards,
    )
    validation = _validate_fix_proposal(before, after)
    proposal_status = {
        "passed": "verified",
        "failed": "rejected",
        "unverified": "inconclusive",
    }.get(validation["status"], "inconclusive")
    return {"proposal_status": proposal_status, "validation": validation}


def _validate_fix_proposal(
    before: dict,
    after: dict,
) -> dict:
    """Compare independent static results for the exact original and proposal."""
    before_issues = before.get("issues", [])
    after_issues = after.get("issues", [])
    actionable_before = sum(
        1 for issue in before_issues
        if isinstance(issue, dict) and issue.get("severity") != "info"
    )
    supported = before.get("supported") is True and after.get("supported") is True
    if not supported:
        return {
            "supported": False,
            "passed": None,
            "status": "unverified",
            "unresolved_findings": None,
            "introduced_findings": None,
            "introduced_unused_findings": None,
            "resolved_findings": None,
            "message": (
                "Independent validation is unavailable for this language."
            ),
        }

    if any(
        not isinstance(issue, dict) or not str(issue.get("title", "")).strip()
        for issue in before_issues
    ):
        return {
            "supported": False,
            "passed": None,
            "status": "unverified",
            "unresolved_findings": None,
            "introduced_findings": None,
            "introduced_unused_findings": None,
            "resolved_findings": None,
            "message": "A baseline finding lacked a stable identity for independent validation.",
        }
    if any(
        not isinstance(issue, dict) or not str(issue.get("title", "")).strip()
        for issue in after_issues
    ):
        return {
            "supported": True,
            "passed": False,
            "status": "failed",
            "unresolved_findings": None,
            "introduced_findings": None,
            "introduced_unused_findings": None,
            "resolved_findings": None,
            "message": "The proposed source produced findings that could not be compared reliably.",
        }

    comparison = compare_static_findings(before_issues, after_issues)
    unresolved = comparison["unresolved_findings"]
    introduced = comparison["introduced_findings"]
    syntax_error = after.get("has_syntax_error") is True
    passed = unresolved == 0 and introduced == 0 and not syntax_error
    has_actionable_baseline = any(
        isinstance(issue, dict) and issue.get("severity") != "info"
        for issue in before_issues
    )
    if not has_actionable_baseline and not introduced and not syntax_error:
        return {
            "supported": True,
            "passed": None,
            "status": "unverified",
            **comparison,
            "resolved_findings": 0,
            "message": (
                "No actionable baseline static findings were available to verify a correction."
            ),
        }
    return {
        "supported": True,
        "passed": passed,
        "status": "passed" if passed else "failed",
        **comparison,
        "resolved_findings": max(
            0,
            actionable_before - comparison["unresolved_findings"],
        ),
        "message": (
            "Independent static analysis found no unresolved or newly introduced actionable findings."
            if passed
            else (
                "Independent static analysis found "
                f"{introduced} newly introduced actionable finding(s), including "
                f"{comparison['introduced_unused_findings']} unused variable/import finding(s)."
                if introduced
                else "Independent static analysis found unresolved baseline findings or invalid syntax."
            )
        ),
    }


# ── POST /api/fix/upload — multipart file upload ──────────────────────────────

@router.post("/upload")
async def fix_upload_route(
    file: UploadFile = File(..., description="Single source file (max 50 MiB) or ZIP archive (max 500 MiB)"),
    download: str    = Form(default="false",
                            description="Use 'false' for reviewable JSON proposals; ZIP downloads are disabled until files are accepted."),
    authenticated_user: str = Depends(require_authenticated_user),
):
    """
    Upload a single source file or a ZIP project archive.
    Maximum upload size: 50 MiB per source file or 500 MiB per ZIP archive.
    """
    if download.lower() != "false":
        raise HTTPException(
            status_code=409,
            detail=(
                "Unreviewed Auto-Fix proposals cannot be downloaded as a ZIP. "
                "Review, validate, and accept each fixed file first."
            ),
        )
    filename = file.filename or "upload"
    try:
        if filename.lower().endswith(".zip"):
            source_files = read_zip_archive(file.file)
        else:
            raw = await file.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Single file exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MiB upload limit.",
                )
            sf = read_single_file(filename, raw)
            source_files = [sf]
    # ── 1. Parse upload ───────────────────────────────────────────────────
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    # ── 2. Static analysis per file ───────────────────────────────────────
    files_for_fix = []
    baseline_by_path = {}
    source_by_path = {}
    team_standards = []
    if firebase_available():
        try:
            team_standards = [
                standard for standard in get_team_standards_for_user(authenticated_user)
                if standard.get("enabled", True)
            ]
        except Exception:
            logger.exception("Could not load team standards for uploaded AutoFix analysis.")
    for sf in source_files:
        analysis = analyze_code(
            language=sf.language,
            code=sf.content,
            team_standards=team_standards,
        )
        baseline_by_path[sf.path] = analysis
        source_by_path[sf.path] = sf.content
        files_for_fix.append({
            "path":     sf.path,
            "language": sf.language,
            "content":  sf.content,
            "issues":   analysis.get("issues", []),
        })

    # ── 3. Auto-fix ───────────────────────────────────────────────────────
    results = auto_fix_multiple(files_for_fix)
    for result in results:
        original_source = source_by_path[result["path"]]
        result["original_code"] = original_source
        proposed_source = result["fixed_code"]
        result["changes"] = calculate_change_hunks(original_source, proposed_source)
        result["change_count"] = len(result["changes"])
        baseline = baseline_by_path[result["path"]]
        proposed_analysis = (
            baseline
            if proposed_source == original_source
            else analyze_code(
                language=result["language"],
                code=proposed_source,
                team_standards=team_standards,
            )
        )
        result["validation"] = _validate_fix_proposal(baseline, proposed_analysis)
        if (
            proposed_source != original_source
            and result["validation"]["status"] == "failed"
        ):
            result.update(
                fixed_code=original_source,
                changes=[],
                change_count=0,
                summary=(
                    "The proposal was rejected by static validation. "
                    f"{result['validation']['message']} The original source was preserved."
                ),
                error=result["validation"]["message"],
                proposal_status="rejected",
            )
        elif (
            proposed_source != original_source
            and result["validation"]["status"] == "unverified"
        ):
            result["summary"] = (
                "A code proposal was generated, but static analysis could not verify it. "
                "Review it carefully before use."
            )
            result["proposal_status"] = "inconclusive"
        elif (
            proposed_source != original_source
            and result["validation"]["status"] == "passed"
        ):
            result["proposal_status"] = "verified"
            result["summary"] = (
                "Available independent static checks passed. Review the proposed source "
                "before using it."
            )

    # Return reviewable JSON only; download requires an explicit user acceptance.
    return [
        {
            "path":          r["path"],
            "language":      r["language"],
            "original_code": r["original_code"],
            "fixed_code":    r["fixed_code"],
            "issues":        r.get("issues", []),
            "changes":       r.get("changes", []),
            "change_count":  r.get("change_count", 0),
            "validation":    r["validation"],
            "summary":       r.get("summary", ""),
            "issues_found":  len(r.get("issues", [])),
            "ai_available":  r["ai_available"],
            "provider":      r.get("provider"),
            "error":         r.get("error"),
            "proposal_status": r.get("proposal_status", "unavailable"),
        }
        for r in results
    ]
