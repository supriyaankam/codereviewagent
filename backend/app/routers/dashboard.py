"""
GET /api/dashboard

Returns real statistics from Firestore for the authenticated user.
Never returns hardcoded counts — Firestore is the single source of truth.
"""

import logging
import os
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth import require_authenticated_user
from app.services.firebase_service import (
    firebase_available,
    get_dashboard_stats,
    get_linked_github_repositories,
    get_repository_dashboard_stats,
    link_github_repository,
)
from app.services.github_app_auth import get_installation_token
from app.services.github_api import GitHubAPIError, GitHubClient

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

_GITHUB_REPOSITORY_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class GitHubRepositoryLinkRequest(BaseModel):
    full_name: str = Field(..., min_length=3, max_length=200)


@router.get("")
def get_dashboard(
    user_id: str = Query(..., description="Firebase UID of the logged-in user"),
    authenticated_user: str = Depends(require_authenticated_user),
):
    """
    Return real dashboard statistics for a user.

    Reads from Firestore:
      - code_reviews  → total reviews + issue counts
      - feedback      → accepted / rejected counts

    Returns:
      {
        "total_reviews":   int,
        "average_quality_score": float | null,
        "quality_scored_reviews": int,
        "total_issues":    int,
        "critical_issues": int,
        "warning_issues":  int,
        "info_issues":     int,
        "accepted_count":  int,
        "rejected_count":  int,
        "recent_reviews":  [ {id, project_name, language, status, overall_risk,
                               issues_count, quality_score, created_at, summary} ]
      }
    """
    if user_id != authenticated_user:
        raise HTTPException(status_code=403, detail="You may only access your own dashboard.")
    if not firebase_available():
        raise HTTPException(
            status_code=503,
            detail=(
                "Firestore is unavailable. Configure FIREBASE_SERVICE_ACCOUNT_PATH "
                "in backend/.env, or set FIREBASE_PROJECT_ID, FIREBASE_CLIENT_EMAIL, "
                "and FIREBASE_PRIVATE_KEY, then restart the backend."
            ),
        )

    try:
        stats = get_dashboard_stats(user_id)
        stats["repository_dashboard"] = get_repository_dashboard_stats(user_id)
        stats["firebase_configured"] = True
        return stats
    except Exception as exc:
        logger.exception("[dashboard] failed for user=%s", user_id)
        raise HTTPException(
            status_code=500,
            detail="Could not load dashboard data from Firestore. Please try again.",
        ) from exc


@router.get("/repositories")
def get_dashboard_repositories(
    authenticated_user: str = Depends(require_authenticated_user),
):
    if not firebase_available():
        raise HTTPException(status_code=503, detail="Firestore is unavailable.")
    try:
        return {"repositories": get_linked_github_repositories(authenticated_user)}
    except Exception as exc:
        logger.exception("[dashboard] failed to list linked GitHub repositories")
        raise HTTPException(
            status_code=500,
            detail="Could not load linked GitHub repositories.",
        ) from exc


@router.post("/repositories", status_code=201)
def add_dashboard_repository(
    body: GitHubRepositoryLinkRequest,
    authenticated_user: str = Depends(require_authenticated_user),
):
    if not firebase_available():
        raise HTTPException(status_code=503, detail="Firestore is unavailable.")
    full_name = body.full_name.strip()
    if not _GITHUB_REPOSITORY_NAME.fullmatch(full_name):
        raise HTTPException(
            status_code=422,
            detail="Repository must use the owner/repository format.",
        )
    allowed_repository_id = os.getenv("CODEGUARD_GITHUB_APP_REPOSITORY_ID", "").strip()
    if not allowed_repository_id.isdigit() or int(allowed_repository_id) <= 0:
        raise HTTPException(
            status_code=503,
            detail="Repository linking is unavailable until the CodeGuard GitHub repository ID is configured.",
        )
    owner, repository_name = full_name.split("/", 1)
    try:
        token = get_installation_token(
            {"metadata": "read"},
            [int(allowed_repository_id)],
        )
        repository = GitHubClient(token=token).get_repository(owner, repository_name)
        repository_id = repository.get("id")
        verified_name = repository.get("full_name")
        if not isinstance(repository_id, (int, str)) or not str(repository_id).strip():
            raise HTTPException(status_code=502, detail="GitHub returned no repository ID.")
        if str(repository_id) != allowed_repository_id:
            raise HTTPException(
                status_code=403,
                detail="Only the configured CodeGuard repository can be linked.",
            )
        if verified_name != full_name:
            raise HTTPException(
                status_code=422,
                detail="Repository name does not match the repository returned by GitHub.",
            )
        linked = link_github_repository(
            authenticated_user,
            str(repository_id),
            full_name,
        )
        return {"repository": linked}
    except GitHubAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("[dashboard] failed to link GitHub repository")
        raise HTTPException(
            status_code=500,
            detail="Could not link the GitHub repository.",
        ) from exc


@router.get("/repository-stats")
def get_repository_dashboard(
    repository_id: str | None = Query(default=None, min_length=1),
    authenticated_user: str = Depends(require_authenticated_user),
):
    if not firebase_available():
        raise HTTPException(status_code=503, detail="Firestore is unavailable.")
    try:
        repositories = get_linked_github_repositories(authenticated_user)
        if repository_id and not any(
            str(repository.get("repository_id")) == repository_id
            for repository in repositories
        ):
            raise HTTPException(status_code=404, detail="Linked repository not found.")
        return get_repository_dashboard_stats(authenticated_user, repository_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("[dashboard] failed to load repository statistics")
        raise HTTPException(
            status_code=500,
            detail="Could not load repository dashboard data.",
        ) from exc
