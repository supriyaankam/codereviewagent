import logging

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_authenticated_user
from app.schemas import AnalyzeRequest
from app.services.code_analyzer import analyze_code

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["analyze"])


@router.post("/analyze")
def analyze_route(
    body: AnalyzeRequest,
    _: str = Depends(require_authenticated_user),
):
    """
    Analyze supported source code without executing it.

    Returns structured issues with category, severity, title,
    description, recommendation, and line number.
    """
    if not body.code.strip():
        raise HTTPException(status_code=422, detail="Code must contain non-whitespace characters.")
    try:
        result = analyze_code(language=body.language, code=body.code)
        return result
    except Exception as exc:
        logger.error("[analyze] static analysis failed  error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Static analysis failed.") from exc
