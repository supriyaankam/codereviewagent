from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional
from collections import Counter
from app.auth import require_authenticated_user
from app.schemas import (
    CodeReviewCreate,
    CodeReviewResponse,
    DeletedReviewHistoryPageResponse,
    ReviewAutoFixUpdate,
    ReviewHistoryPageResponse,
)
from app.services.firebase_service import (
    ActiveReviewConflictError,
    ExpiredTrashReviewError,
    ReviewAlreadyInTrashError,
    ReviewNotFoundError,
    create_code_review,
    get_code_reviews,
    get_code_reviews_page,
    get_deleted_code_reviews_page,
    get_code_review_by_id,
    move_code_review_to_trash,
    permanently_delete_trashed_review,
    restore_deleted_code_review,
    get_issues_by_review,
    get_feedback,
    update_code_review,
    InvalidReviewCursor,
    firebase_available,
)
from app.services.auto_fix_service import (
    auto_fix_code,
    auto_fix_finding,
    auto_fix_findings,
    calculate_change_hunks,
    compare_static_findings,
    unused_static_findings,
    validation_retry_feedback,
)
from app.services.code_analyzer import analyze_code
from app.analyzers.language_analyzer import source_parser_status
import logging
import re

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/reviews", tags=["reviews"])

_NO_FIREBASE = HTTPException(
    status_code=503,
    detail="Firebase is not configured. Add credentials to backend/.env to enable this feature.",
)


# ── Fix request / response schemas ───────────────────────────────────────────

class ReviewFixRequest(BaseModel):
    code:            str = Field(..., min_length=1, max_length=100_000, description="Original source code to fix")
    language:        str = Field(..., min_length=1, max_length=60,
                                 description="TARGET language selected by the user")
    source_language: str = Field(default="",
                                 description="Actual language of the submitted code (empty = same as language)")
    issues:          list[dict] = Field(default_factory=list, max_length=100, description="Issues detected by previous review")
    filename:        Optional[str] = Field(default="code.py")
    review_id:       Optional[str] = Field(default=None, max_length=200)


class FixChange(BaseModel):
    issue:  str = ""
    change: str = ""


class ProposedFixChange(BaseModel):
    line:     int
    original: str
    fixed:    str
    reason:   str


class ReviewFixResponse(BaseModel):
    fixed_code:      str
    changes:         list[FixChange] = []
    proposed_changes: list[ProposedFixChange] = Field(default_factory=list)
    summary:         str = ""
    ai_available:    bool
    error:           Optional[str] = None
    source_language: str = ""
    target_language: str = ""
    is_conversion:   bool = False
    reanalysis:      Optional[dict] = None
    validation:      dict = Field(default_factory=dict)
    original_region: Optional[str] = None
    proposed_region: Optional[str] = None
    line_range:      Optional[dict] = None


_REANALYZABLE_SOURCES = {
    "ast", "pylint", "bandit", "secrets", "syntax", "tree_sitter", "team_standard",
}


def _finding_identity(issue: dict) -> tuple[str, str]:
    title = re.sub(r"^\[[^\]]+\]\s*", "", str(issue.get("title") or "")).strip().lower()
    category = str(issue.get("category") or "").strip().lower()
    return title, category


def _validation_finding_identity(issue: dict) -> tuple[str, str, str]:
    title, category = _finding_identity(issue)
    unused_detail = ""
    if re.search(r"\b(?:W0611|W0612|W0614|F401)\b", str(issue.get("title") or ""), re.IGNORECASE):
        unused_detail = " ".join(str(issue.get("description") or "").lower().split())
    return title, category, unused_detail


def _fix_validation(
    selected_issues: list[dict],
    baseline: dict,
    analysis: dict,
    language: str,
    *,
    code_changed: bool,
) -> dict:
    baseline_supported = baseline.get("supported") is True
    after_supported = analysis.get("supported") is True
    baseline_identities = Counter(
        _validation_finding_identity(issue)
        for issue in baseline.get("issues", [])
        if isinstance(issue, dict)
    )
    selected_static = [
        issue for issue in selected_issues
        if str(issue.get("source") or "").strip().lower() in _REANALYZABLE_SOURCES
    ]
    selected_present_before = []
    for issue in selected_static:
        identity = _validation_finding_identity(issue)
        if baseline_identities[identity] > 0:
            baseline_identities[identity] -= 1
            selected_present_before.append(issue)

    if not code_changed:
        if selected_static and len(selected_present_before) == len(selected_static):
            message = "No code changes were generated; the selected static finding(s) remain unresolved."
        elif selected_static and not selected_present_before:
            message = (
                "The selected static finding(s) were already absent from the submitted source; "
                "no fix is reported as applied."
            )
        else:
            message = "No code changes were generated; no selected finding is reported as fixed."
        return {
            "status": "no_changes",
            "message": message,
            "selected_findings_present_before": len(selected_present_before),
            "selected_findings_checked": len(selected_static),
        }

    if not baseline_supported or not after_supported:
        return {
            "status": "unverified",
            "message": f"No static validator is configured for {language}; the proposal was not verified.",
        }
    if analysis.get("has_syntax_error"):
        return {
            "status": "failed",
            "message": f"The proposed {language} code contains a syntax error.",
        }

    comparison = compare_static_findings(
        baseline.get("issues", []),
        analysis.get("issues", []),
    )
    if comparison["introduced_findings"]:
        return {
            "status": "failed",
            "message": (
                "The proposed code introduced "
                f"{comparison['introduced_findings']} actionable static finding(s), "
                f"including {comparison['introduced_unused_findings']} unused variable/import finding(s)."
            ),
            **comparison,
        }

    sources = {
        str(issue.get("source") or "").strip().lower()
        for issue in selected_issues
    }
    if not selected_issues or not sources.issubset(_REANALYZABLE_SOURCES):
        return {
            "status": "unverified",
            "message": (
                f"{language} syntax validation passed, but the selected finding could not "
                "be independently checked by the available analyzers."
            ),
            **comparison,
        }

    if len(selected_present_before) != len(selected_static):
        return {
            "status": "unverified",
            "message": (
                "The selected finding was not present in baseline static analysis; "
                "its resolution cannot be attributed to this proposal."
            ),
            **comparison,
        }

    remaining = Counter(
        _validation_finding_identity(issue)
        for issue in analysis.get("issues", [])
        if isinstance(issue, dict)
    )
    unresolved = []
    for issue in selected_issues:
        identity = _validation_finding_identity(issue)
        if remaining[identity] > 0:
            remaining[identity] -= 1
            unresolved.append(issue)
    if unresolved:
        titles = ", ".join(str(issue.get("title") or "selected finding") for issue in unresolved)
        return {
            "status": "failed",
            "message": f"The updated code still has selected finding(s): {titles}.",
            **comparison,
        }

    parser_only_languages = {
        "javascript", "js", "typescript", "ts", "java", "csharp", "c#",
        "go", "ruby", "php", "cpp", "c++", "c", "rust", "kotlin", "swift",
    }
    if language.strip().lower() in parser_only_languages and not sources.issubset(
        {"tree_sitter", "team_standard"}
    ):
        return {
            "status": "unverified",
            "message": (
                f"{language} syntax validation passed, but no semantic analyzer is configured "
                "to verify the selected finding."
            ),
            **comparison,
        }
    return {
        "status": "passed",
        "message": f"The selected static finding is no longer reported for the updated {language} code.",
        **comparison,
    }


def _review_finding_signature(issue: dict) -> tuple[str, str, str, str, str, int, int] | None:
    title, category = _finding_identity(issue)
    if not title:
        return None

    def positive_int(*keys: str) -> int:
        for key in keys:
            value = issue.get(key)
            if isinstance(value, bool):
                continue
            try:
                number = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if number > 0:
                return number
        return 0

    return (
        title,
        category,
        str(issue.get("source") or "").strip().lower(),
        str(issue.get("rule_id") or issue.get("standard_id") or issue.get("rule") or "").strip().lower(),
        str(issue.get("standard_id") or "").strip().lower(),
        positive_int("line", "line_number", "start_line"),
        positive_int("column", "start_column"),
    )


def _verify_fix_selection_for_review(
    review_id: str | None,
    user_id: str,
    source_code: str,
    selected_issues: list[dict],
) -> dict | None:
    if not review_id:
        return None
    if not firebase_available():
        raise _NO_FIREBASE

    try:
        review = get_code_review_by_id(review_id)
    except Exception as exc:
        logger.exception("[reviews/fix] could not load source review")
        raise HTTPException(status_code=503, detail="Could not verify the selected review.") from exc
    if review is None or review.get("author_id", review.get("authorId")) != user_id:
        raise HTTPException(status_code=404, detail="Review not found.")

    saved_code = review.get("code", review.get("source_code"))
    if saved_code != source_code:
        raise HTTPException(
            status_code=409,
            detail="The submitted source no longer matches this review. Reanalyze before requesting a fix.",
        )

    saved_issues = [
        issue
        for key in ("ai_issues", "static_issues")
        for issue in review.get(key, [])
        if isinstance(issue, dict)
    ]
    if not saved_issues:
        saved_issues = [
            issue for issue in review.get("issues", [])
            if isinstance(issue, dict)
        ]
    available = Counter(
        signature
        for issue in saved_issues
        if (signature := _review_finding_signature(issue)) is not None
    )
    requested = Counter(
        signature
        for issue in selected_issues
        if (signature := _review_finding_signature(issue)) is not None
    )
    if (
        len(requested) == 0
        or sum(requested.values()) != len(selected_issues)
        or any(count > available[identity] for identity, count in requested.items())
    ):
        raise HTTPException(
            status_code=409,
            detail="The selected finding does not belong to this review and source version.",
        )
    return review


def _verified_fix_changes(
    selected_issues: list[dict],
    baseline: dict,
    analysis: dict,
    language: str,
    *,
    code_changed: bool,
    validation: dict,
) -> list[dict[str, str]]:
    if (
        not code_changed
        or validation.get("status") != "passed"
        or not baseline.get("supported")
        or not analysis.get("supported")
        or analysis.get("has_syntax_error")
    ):
        return []

    parser_only_languages = {
        "javascript", "js", "typescript", "ts", "java", "csharp", "c#",
        "go", "ruby", "php", "cpp", "c++", "c", "rust", "kotlin", "swift",
    }
    remaining = {
        _finding_identity(issue)
        for issue in analysis.get("issues", [])
        if isinstance(issue, dict)
    }
    present_before = {
        _finding_identity(issue)
        for issue in baseline.get("issues", [])
        if isinstance(issue, dict)
    }
    verified = []
    seen = set()
    for issue in selected_issues:
        identity = _finding_identity(issue)
        source = str(issue.get("source") or "").strip().lower()
        if source not in _REANALYZABLE_SOURCES:
            continue
        if language.strip().lower() in parser_only_languages and source not in {
            "tree_sitter", "team_standard",
        }:
            continue
        if identity not in present_before or identity in remaining or identity in seen:
            continue
        seen.add(identity)
        verified.append({
            "issue": str(issue.get("title") or "Selected static finding")[:300],
            "change": (
                f"The selected finding is no longer reported by the available {language} "
                "static checks after re-analysis."
            ),
        })
    return verified


def _verified_fix_summary(
    language: str,
    validation: dict,
    verified_changes: list[dict[str, str]],
    selected_issues: list[dict],
    *,
    code_changed: bool,
    is_conversion: bool,
) -> str:
    if not code_changed:
        return "No code changes were generated; no corrections are reported as applied."
    if verified_changes:
        return (
            f"Available {language} static checks no longer report "
            f"{len(verified_changes)} selected finding(s) after re-analysis."
        )
    if validation.get("status") == "failed":
        return f"A code proposal was generated, but selected {language} finding(s) remain."
    if is_conversion and not selected_issues:
        return (
            f"A conversion proposal for {language} was generated and passed syntax validation; "
            "review it before applying."
        )
    return (
        f"A code proposal was generated, but available {language} checks could not "
        "independently verify the selected finding(s)."
    )


@router.post("", response_model=CodeReviewResponse, status_code=201)
def create_review_route(
    body: CodeReviewCreate,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Submit a new code review record."""
    if body.user_id != authenticated_user:
        raise HTTPException(status_code=403, detail="You may only submit reviews for your own account.")
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        return create_code_review(
            user_id=body.user_id,
            project_id=body.project_id,
            project_name=body.project_name,
            language=body.language,
            code=body.code,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("", response_model=list[CodeReviewResponse])
def get_reviews_route(
    user_id: str = Query(..., description="Firebase UID"),
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Return code reviews belonging to the authenticated user."""
    if user_id != authenticated_user:
        raise HTTPException(status_code=403, detail="You may only access your own review history.")
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        return get_code_reviews(user_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/page", response_model=ReviewHistoryPageResponse)
def get_reviews_page_route(
    user_id: str = Query(..., description="Firebase UID"),
    cursor: Optional[str] = Query(default=None, max_length=4096),
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Return one cursor-paginated page of reviews for the authenticated user."""
    if user_id != authenticated_user:
        raise HTTPException(status_code=403, detail="You may only access your own review history.")
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        return get_code_reviews_page(user_id, cursor)
    except InvalidReviewCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid review cursor.") from exc
    except Exception as exc:
        logger.exception("[reviews/page] failed for user=%s", user_id)
        raise HTTPException(
            status_code=500,
            detail="Could not load review history.",
        ) from exc


@router.get("/trash/page", response_model=DeletedReviewHistoryPageResponse)
def get_deleted_reviews_page_route(
    user_id: str = Query(..., description="Firebase UID"),
    cursor: Optional[str] = Query(default=None, max_length=4096),
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Return one cursor-paginated page of unexpired Trash reviews."""
    if user_id != authenticated_user:
        raise HTTPException(status_code=403, detail="You may only access your own review history.")
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        return get_deleted_code_reviews_page(user_id, cursor)
    except InvalidReviewCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid Trash cursor.") from exc
    except Exception as exc:
        logger.exception("[reviews/trash/page] failed for user=%s", user_id)
        raise HTTPException(
            status_code=500,
            detail="Could not load Recently Deleted reviews.",
        ) from exc


@router.post("/trash/{review_id}/restore", status_code=204)
def restore_deleted_review_route(
    review_id: str,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Restore an unexpired Trash review to its original Firestore ID."""
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        restore_deleted_code_review(review_id, authenticated_user)
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Deleted review not found.") from exc
    except ExpiredTrashReviewError as exc:
        raise HTTPException(status_code=410, detail="This deleted review has expired.") from exc
    except ActiveReviewConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="An active review with this ID already exists.",
        ) from exc
    except Exception as exc:
        logger.exception("[reviews/trash/restore] failed for review_id=%s", review_id)
        raise HTTPException(
            status_code=500,
            detail="Could not restore the deleted review.",
        ) from exc


@router.delete("/trash/{review_id}", status_code=204)
def permanently_delete_trashed_review_route(
    review_id: str,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Permanently delete only the caller's Trash review document."""
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        permanently_delete_trashed_review(review_id, authenticated_user)
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Deleted review not found.") from exc
    except Exception as exc:
        logger.exception("[reviews/trash/delete] failed for review_id=%s", review_id)
        raise HTTPException(
            status_code=500,
            detail="Could not permanently delete the review.",
        ) from exc


@router.delete("/{review_id}", status_code=204)
def delete_review_route(
    review_id: str,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Delete a review belonging to the authenticated user."""
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        move_code_review_to_trash(review_id, authenticated_user)
    except ReviewNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Review not found.") from exc
    except ReviewAlreadyInTrashError as exc:
        raise HTTPException(status_code=409, detail="Review already exists in Trash.") from exc
    except Exception as exc:
        logger.exception("[reviews/delete] failed for review_id=%s", review_id)
        raise HTTPException(
            status_code=500,
            detail="Could not delete the review.",
        ) from exc


def _first_saved_value(record: dict, *field_names: str):
    for field_name in field_names:
        if field_name in record and record[field_name] is not None:
            return record[field_name]
    return None


def _saved_value(records: list[dict], *field_names: str):
    for record in records:
        if isinstance(record, dict):
            value = _first_saved_value(record, *field_names)
            if value is not None:
                return value
    return None


def _normalize_saved_issue(issue: dict) -> dict:
    normalized = dict(issue)
    aliases = {
        "title": ("title", "name", "rule_name"),
        "description": ("description", "explanation", "message"),
        "recommendation": (
            "recommendation", "suggested_fix", "recommended_solution", "fix",
        ),
        "line": ("line", "line_number", "lineNumber"),
        "severity": ("severity", "risk_level"),
        "category": ("category", "type"),
        "source": ("source", "analyzer", "tool"),
    }
    for target, names in aliases.items():
        value = _first_saved_value(issue, *names)
        if value is not None:
            normalized[target] = value
    if "explanation" not in normalized and normalized.get("description"):
        normalized["explanation"] = normalized["description"]
    try:
        if "line" in normalized:
            normalized["line"] = int(normalized["line"] or 0)
    except (TypeError, ValueError):
        normalized.pop("line", None)
    return normalized


def _merge_saved_issues(*groups: list[dict]) -> list[dict]:
    merged = []
    seen = set()
    identity_fields = (
        "title", "description", "recommendation", "line",
        "severity", "category",
    )
    for group in groups:
        if not isinstance(group, list):
            continue
        for issue in group:
            if not isinstance(issue, dict):
                continue
            normalized = _normalize_saved_issue(issue)
            identity = tuple(str(normalized.get(field, "")).strip() for field in identity_fields)
            if identity in seen:
                continue
            seen.add(identity)
            merged.append(normalized)
    return merged


def _session_response(review: dict, authenticated_user: str) -> dict:
    review = dict(review)
    review_id = review.get("id")
    ai_result = review.get("ai_result", {})
    static_result = review.get("static_result", review.get("static_analysis", {}))
    metadata = review.get("analysis_metadata", review.get("analysis", {}))
    ai_result = ai_result if isinstance(ai_result, dict) else {}
    static_result = static_result if isinstance(static_result, dict) else {}
    metadata = metadata if isinstance(metadata, dict) else {}
    ai_records = [review, ai_result, metadata]
    static_records = [review, static_result, metadata]
    saved_static_metadata = _saved_value(
        [review, static_result, metadata],
        "static_analyzer_metadata",
        "static_metadata",
        "analyzer_metadata",
        "metadata",
    )

    aliases = {
        "project_name": ([review], ("project_name", "projectName", "project")),
        "language": ([review], ("language", "programming_language", "programmingLanguage")),
        "code": ([review], ("code", "source_code", "submitted_code", "original_code")),
        "overall_risk": ([review], ("overall_risk", "risk_level", "risk")),
        "ai_summary": (ai_records, ("ai_summary", "review_summary")),
        "summary": (ai_records, ("ai_summary", "summary", "review_summary")),
        "quality_score": (
            [review, metadata], ("quality_score", "code_quality_score", "qualityScore", "quality_metrics"),
        ),
        "issues": ([review], ("issues", "findings", "review_findings")),
        "ai_available": (ai_records, ("ai_available", "ai_analysis_available", "available")),
        "static_supported": (
            [review, static_result, saved_static_metadata if isinstance(saved_static_metadata, dict) else {}],
            ("static_supported", "static_analysis_supported", "analyzer_supported", "supported"),
        ),
        "static_metadata": (
            [review, static_result, metadata],
            ("static_analyzer_metadata", "static_metadata", "analyzer_metadata"),
        ),
        "static_summary": (
            [review, static_result, metadata],
            ("static_summary",),
        ),
        "issues_count": (
            [review],
            ("total_issue_count", "issues_count", "issue_count", "total_issues"),
        ),
        "ai_failure_reason": (
            [review, ai_result, metadata],
            ("ai_failure_reason", "fallback_reason"),
        ),
        "ai_failure_category": (
            [review, ai_result, metadata],
            ("ai_failure_category", "failure_category"),
        ),
        "ai_retry_after_at": (
            [review, ai_result, metadata],
            ("ai_retry_after_at", "retry_after_at"),
        ),
        "analysis_status": ([review, metadata], ("analysis_status", "status")),
        "critical_count": ([review], ("critical_count", "critical_issues")),
        "warning_count": ([review], ("warning_count", "warning_issues")),
        "info_count": ([review], ("info_count", "info_issues")),
        "auto_fix": ([review], ("auto_fix", "auto_fix_result", "autofix", "autofix_result")),
    }
    for target, (records, names) in aliases.items():
        value = _saved_value(records, *names)
        if value is not None:
            review[target] = value
    if "static_summary" not in review:
        nested_static_summary = _saved_value([static_result], "summary")
        if nested_static_summary is not None:
            review["static_summary"] = nested_static_summary
    if "ai_summary" not in review and review.get("ai_available") is not False:
        legacy_summary = _saved_value(ai_records, "summary", "review_summary")
        if legacy_summary is not None:
            review["ai_summary"] = legacy_summary
    if "static_metadata" not in review:
        legacy_static_metadata = {}
        for key in (
            "static_language",
            "static_supported",
            "has_syntax_error",
            "static_summary",
            "static_message",
        ):
            if key in review and review[key] is not None:
                metadata_key = {
                    "static_supported": "supported",
                    "static_language": "language",
                    "static_summary": "summary",
                    "static_message": "message",
                }.get(key, key)
                legacy_static_metadata[metadata_key] = review[key]
        if legacy_static_metadata:
            review["static_metadata"] = legacy_static_metadata
    if "ai_issues" not in review:
        value = _saved_value([review], "ai_findings", "aiIssues")
        if value is None:
            value = _saved_value([ai_result], "issues", "findings")
        if value is not None:
            review["ai_issues"] = value
    if "static_issues" not in review:
        value = _saved_value([review], "static_findings", "staticIssues")
        if value is None:
            value = _saved_value([static_result], "static_issues", "static_findings", "issues", "findings")
        if value is not None:
            review["static_issues"] = value

    if isinstance(review.get("issues"), list):
        classified = {"ai": [], "static": []}
        for issue in review["issues"]:
            if not isinstance(issue, dict):
                continue
            normalized = _normalize_saved_issue(issue)
            source = str(normalized.get("source", "")).strip().lower()
            issue_type = str(issue.get("analysis_type", issue.get("finding_type", ""))).strip().lower()
            if source in {"ai", "llm", "groq", "openai"} or issue_type == "ai":
                classified["ai"].append(normalized)
            else:
                classified["static"].append(normalized)
        if "ai_issues" not in review and classified["ai"]:
            review["ai_issues"] = classified["ai"]
        if "static_issues" not in review and classified["static"]:
            review["static_issues"] = classified["static"]

    if "quality_score" in review and not isinstance(review["quality_score"], dict):
        review["quality_score"] = {"score": review["quality_score"]}
    if isinstance(review.get("ai_issues"), list):
        review["ai_issues"] = [
            _normalize_saved_issue(issue)
            for issue in review["ai_issues"]
            if isinstance(issue, dict)
        ]
    if isinstance(review.get("static_issues"), list):
        review["static_issues"] = [
            _normalize_saved_issue(issue)
            for issue in review["static_issues"]
            if isinstance(issue, dict)
        ]

    stored_issues = get_issues_by_review(review_id) if review_id else []
    linked_ai_issues = []
    linked_static_issues = []
    for issue in stored_issues:
        normalized = _normalize_saved_issue(issue)
        source = str(normalized.get("source", "")).strip().lower()
        if source in {"ai", "llm", "groq", "openai"}:
            linked_ai_issues.append(normalized)
        else:
            linked_static_issues.append(normalized)

    if "ai_issues" in review or linked_ai_issues:
        review["ai_issues"] = _merge_saved_issues(
            review.get("ai_issues", []),
            linked_ai_issues,
        )
    if "static_issues" in review or linked_static_issues:
        review["static_issues"] = _merge_saved_issues(
            review.get("static_issues", []),
            linked_static_issues,
        )

    feedback = [
        item for item in get_feedback(authenticated_user)
        if item.get("review_id") == review_id
    ]
    return {**review, "review_id": review_id, "feedback": feedback}


@router.get("/latest")
def get_latest_review_route(
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Return the most recently saved review belonging to the caller."""
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        reviews = get_code_reviews(authenticated_user)
        latest = next((
            review for review in reviews
            if review.get("analysis_status", review.get("status"))
            in {"completed", "partial", "failed"}
        ), None)
        return _session_response(latest, authenticated_user) if latest else None
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Could not load the saved review.") from exc


@router.get("/{review_id}")
def get_review_by_id_route(
    review_id: str,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Return a single code review by its Firestore document ID."""
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        review = get_code_review_by_id(review_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.get("author_id", review.get("authorId")) != authenticated_user:
        raise HTTPException(status_code=404, detail="Review not found.")
    try:
        return _session_response(review, authenticated_user)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Could not load the saved review.") from exc


@router.patch("/{review_id}/autofix")
def update_review_autofix_route(
    review_id: str,
    body: ReviewAutoFixUpdate,
    authenticated_user: str = Depends(require_authenticated_user),
):
    """Persist an Auto-Fix proposal and whether the user accepted it."""
    if not firebase_available():
        raise _NO_FIREBASE
    try:
        review = get_code_review_by_id(review_id)
        if review is None or review.get("author_id", review.get("authorId")) != authenticated_user:
            raise HTTPException(status_code=404, detail="Review not found.")
        if body.fixed_code == body.original_code:
            raise HTTPException(
                status_code=409,
                detail="A no-change proposal cannot be saved as an Auto-Fix correction.",
            )
        review_code = review.get("code", review.get("source_code"))
        if body.accepted:
            if body.original_code != review_code and body.fixed_code != review_code:
                raise HTTPException(
                    status_code=409,
                    detail="The accepted Auto-Fix does not match this review's source version.",
                )
        elif body.original_code != review_code:
            raise HTTPException(
                status_code=409,
                detail="The Auto-Fix proposal belongs to a different source version.",
            )
        update_code_review(review_id, {"auto_fix": body.model_dump()})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Could not save the Auto-Fix state.") from exc
    return {"saved": True}


# ── POST /api/reviews/fix ─────────────────────────────────────────────────────

@router.post("/fix", response_model=ReviewFixResponse)
def fix_review_route(
    body: ReviewFixRequest,
    _authenticated_user: str = Depends(require_authenticated_user),
):
    """
    Auto-fix a piece of code based on previously detected issues.

    Workflow:
      1. Send code + issues to Groq → get corrected code
      2. Run static re-analysis on the corrected code
      3. Return corrected code + proposed source diffs + verified findings + re-analysis results

    Code is NEVER executed.
    """
    logger.info("[reviews/fix] fix request  target_lang=%s  source_lang=%s  issues=%d  code_chars=%d",
                body.language, body.source_language or "(same)", len(body.issues), len(body.code))
    saved_review = _verify_fix_selection_for_review(
        body.review_id,
        _authenticated_user,
        body.code,
        body.issues,
    )
    try:
        if saved_review is not None:
            baseline_raw = {
                "issues": saved_review.get("static_issues", []),
                "supported": saved_review.get("static_supported") is True,
                "has_syntax_error": bool(
                    (saved_review.get("static_metadata") or {}).get("has_syntax_error")
                ),
            }
        else:
            baseline_raw = analyze_code(language=body.language, code=body.code)
    except Exception:
        baseline_raw = None
        logger.exception("[reviews/fix] baseline analysis failed")

    # Step 1: AI auto-fix / conversion using Groq
    targeted_finding = (
        len(body.issues) == 1
        and (body.source_language or body.language).strip().lower() == body.language.strip().lower()
    )
    same_language = (
        (body.source_language or body.language).strip().lower()
        == body.language.strip().lower()
    )
    if targeted_finding:
        finding = body.issues[0]
        fix_result = auto_fix_finding(
            code=body.code,
            language=body.language,
            issue=finding,
            filename=body.filename or f"code.{body.language.lower()}",
            finding_id=str(finding.get("finding_id") or finding.get("id") or "0"),
        )
    elif same_language:
        fix_result = auto_fix_findings(
            code=body.code,
            language=body.language,
            issues=body.issues,
            filename=body.filename or f"code.{body.language.lower()}",
        )
    else:
        fix_result = auto_fix_code(
            code=body.code,
            language=body.language,
            issues=body.issues,
            filename=body.filename or f"code.{body.language.lower()}",
            source_language=body.source_language or "",
        )

    if fix_result.get("ai_available") and source_parser_status(
        body.language,
        fix_result.get("fixed_code", ""),
    ) is False:
        fix_result.update(
            fixed_code=body.code,
            changes=[],
            summary=(
                f"The generated {body.language} code failed syntax validation; "
                "the original source was preserved."
            ),
            ai_available=False,
            error=f"The generated {body.language} code failed syntax validation.",
        )

    # Step 2: Re-analyze changed code using the TARGET language.
    reanalysis = None
    validation = {"status": "unverified", "message": "Static validation could not be completed."}
    try:
        code_changed = fix_result["fixed_code"] != body.code
        if code_changed:
            reanalysis_raw = analyze_code(
                language=body.language,
                code=fix_result["fixed_code"],
            )
        else:
            reanalysis_raw = baseline_raw or analyze_code(
                language=body.language,
                code=body.code,
            )
        validation = (
            _fix_validation(
                body.issues,
                baseline_raw or {},
                reanalysis_raw,
                body.language,
                code_changed=code_changed,
            )
            if fix_result.get("ai_available")
            else {
                "status": "unverified",
                "message": fix_result.get("error")
                or "No AI-generated proposal was produced; the original code was preserved.",
            }
        )
        if (
            fix_result.get("ai_available")
            and validation.get("status") == "failed"
            and (
                validation.get("introduced_unused_findings", 0)
                or validation.get("unresolved_unused_findings", 0)
            )
        ):
            feedback = validation_retry_feedback(
                unused_static_findings(reanalysis_raw.get("issues", []))
            )
            if feedback:
                logger.info(
                    "[reviews/fix] validation_retry retrying=true unused_findings=%d",
                    len(unused_static_findings(reanalysis_raw.get("issues", []))),
                )
                retry_result = auto_fix_code(
                    code=body.code,
                    language=body.language,
                    issues=body.issues,
                    filename=body.filename or f"code.{body.language.lower()}",
                    request_mode="validation_retry",
                    validation_feedback=feedback,
                )
                retry_source = retry_result.get("fixed_code", body.code)
                if (
                    retry_result.get("ai_available")
                    and retry_source != body.code
                    and source_parser_status(body.language, retry_source) is not False
                ):
                    retry_analysis = analyze_code(
                        language=body.language,
                        code=retry_source,
                    )
                    retry_validation = _fix_validation(
                        body.issues,
                        baseline_raw or {},
                        retry_analysis,
                        body.language,
                        code_changed=True,
                    )
                    comparison = compare_static_findings(
                        (baseline_raw or {}).get("issues", []),
                        retry_analysis.get("issues", []),
                    )
                    retry_is_static_clean = (
                        comparison["introduced_findings"] == 0
                        and comparison["unresolved_findings"] == 0
                        and comparison["unresolved_unused_findings"] == 0
                    )
                    if (
                        retry_validation.get("status") in {"passed", "unverified"}
                        and retry_is_static_clean
                    ):
                        fix_result = retry_result
                        reanalysis_raw = retry_analysis
                        validation = retry_validation
                    elif retry_validation.get("status") == "failed":
                        validation = retry_validation
                        reanalysis_raw = retry_analysis

            if validation.get("status") == "failed":
                fix_result.update(
                    fixed_code=body.code,
                    changes=[],
                    summary=(
                        "The proposal was rejected after static validation; "
                        "the original source was preserved."
                    ),
                    error=validation["message"],
                )
        reanalysis = {
            "issues":           reanalysis_raw.get("issues", []),
            "summary":          reanalysis_raw.get("summary", {}),
            "has_syntax_error": reanalysis_raw.get("has_syntax_error", False),
            "supported":        reanalysis_raw.get("supported", False),
            "language":         body.language,
            "message":          reanalysis_raw.get("message"),
            "capabilities":     reanalysis_raw.get("capabilities", []),
        }
        logger.info("[reviews/fix] re-analysis  language=%s  remaining=%d",
                    body.language, len(reanalysis["issues"]))
    except Exception as exc:  # noqa: BLE001
        validation = {"status": "unverified", "message": "Static validation failed to run."}
        logger.exception("[reviews/fix] re-analysis failed")

    if fix_result.get("ai_available"):
        code_changed = fix_result["fixed_code"] != body.code
        verified_changes = _verified_fix_changes(
            body.issues,
            baseline_raw or {},
            reanalysis or {},
            body.language,
            code_changed=code_changed,
            validation=validation,
        )
        fix_result["changes"] = verified_changes
        fix_result["summary"] = _verified_fix_summary(
            body.language,
            validation,
            verified_changes,
            body.issues,
            code_changed=code_changed,
            is_conversion=fix_result.get("is_conversion", False),
        )
    unlocated_count = fix_result.get("unlocated_issue_count", 0)
    if isinstance(unlocated_count, int) and unlocated_count > 0:
        validation["unmodified_findings_without_regions"] = unlocated_count
        validation["message"] = (
            validation.get("message", "").rstrip()
            + f" {unlocated_count} finding(s) without parser-validated source regions were not modified."
        ).strip()

    return ReviewFixResponse(
        fixed_code=fix_result["fixed_code"],
        changes=[FixChange(**c) for c in fix_result.get("changes", [])],
        proposed_changes=[
            ProposedFixChange(**change)
            for change in calculate_change_hunks(body.code, fix_result["fixed_code"])
        ],
        summary=fix_result.get("summary", ""),
        ai_available=fix_result["ai_available"],
        error=fix_result.get("error"),
        source_language=fix_result.get("source_language", body.source_language or body.language),
        target_language=fix_result.get("target_language", body.language),
        is_conversion=fix_result.get("is_conversion", False),
        reanalysis=reanalysis,
        validation=validation,
        original_region=fix_result.get("original_region"),
        proposed_region=fix_result.get("replacement_region"),
        line_range=(
            {
                "start": fix_result["patch_start_line"],
                "end": fix_result["patch_end_line"],
            }
            if "patch_start_line" in fix_result
            else None
        ),
    )
