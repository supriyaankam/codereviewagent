from fastapi import APIRouter, Depends, Query

from app.auth import require_role
from app.services.firebase_service import get_audit_logs

router = APIRouter(
    prefix="/api/audit-logs",
    tags=["audit"],
)


@router.get("")
def read_audit_logs(
    limit: int = Query(default=100, ge=1, le=100),
    _: str = Depends(require_role("admin")),
):
    """Allow only admins to view security audit logs."""
    return get_audit_logs(limit)