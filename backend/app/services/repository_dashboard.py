"""Aggregation helpers for repository-scoped review findings."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.analyzers.finding_identity import finding_identity

_SEVERITIES = ("critical", "error", "warning", "info", "unknown")


def _utc_datetime(value: Any) -> datetime | None:
    if hasattr(value, "to_datetime"):
        value = value.to_datetime()
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _empty_severity_counts() -> dict[str, int]:
    return {severity: 0 for severity in _SEVERITIES}


def aggregate_repository_findings(
    repositories: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate persisted findings from the inclusive preceding 30-day UTC window."""
    end = _utc_datetime(now or datetime.now(timezone.utc))
    if end is None:
        raise ValueError("now must be a datetime.")
    start = end - timedelta(days=30)

    repository_rows: dict[str, dict[str, Any]] = {}
    for repository in repositories:
        repository_id = str(repository.get("repository_id", "")).strip()
        if not repository_id:
            continue
        repository_rows[repository_id] = {
            "repository_id": repository_id,
            "repository_name": str(repository.get("full_name") or repository_id),
            "total_findings": 0,
            "severity_counts": _empty_severity_counts(),
            "hotspots": [],
        }

    seen: set[tuple[str, str, tuple[Any, ...]]] = set()
    hotspots: dict[tuple[str, str], dict[str, Any]] = {}
    repository_hotspots: dict[str, dict[str, dict[str, Any]]] = {
        repository_id: {} for repository_id in repository_rows
    }
    total_findings = 0
    severity_counts = _empty_severity_counts()

    for finding in findings:
        repository_id = str(finding.get("repository_id", "")).strip()
        repository = repository_rows.get(repository_id)
        if repository is None:
            continue

        created_at = _utc_datetime(finding.get("created_at"))
        if created_at is None or not start <= created_at <= end:
            continue

        review_id = str(finding.get("review_id", "")).strip()
        file_path = str(finding.get("file_path", finding.get("path", ""))).strip()
        identity = finding_identity(finding, file_path=file_path)
        if not review_id or not file_path or identity is None:
            continue

        duplicate_key = (repository_id, review_id, identity)
        if duplicate_key in seen:
            continue
        seen.add(duplicate_key)

        severity = str(finding.get("severity", "")).strip().lower()
        if severity not in _SEVERITIES:
            severity = "unknown"

        repository["total_findings"] += 1
        repository["severity_counts"][severity] += 1
        total_findings += 1
        severity_counts[severity] += 1

        hotspot_key = (repository_id, identity[0])
        hotspot = hotspots.setdefault(hotspot_key, {
            "repository_id": repository_id,
            "repository_name": repository["repository_name"],
            "file_path": identity[0],
            "total_findings": 0,
            "severity_counts": _empty_severity_counts(),
        })
        hotspot["total_findings"] += 1
        hotspot["severity_counts"][severity] += 1
        repository_hotspot = repository_hotspots[repository_id].setdefault(
            identity[0],
            {
                "repository_id": repository_id,
                "repository_name": repository["repository_name"],
                "file_path": identity[0],
                "total_findings": 0,
                "severity_counts": _empty_severity_counts(),
            },
        )
        repository_hotspot["total_findings"] += 1
        repository_hotspot["severity_counts"][severity] += 1

    for repository_id, repository in repository_rows.items():
        repository["hotspots"] = sorted(
            repository_hotspots[repository_id].values(),
            key=lambda item: (
                -item["total_findings"],
                item["file_path"].casefold(),
            ),
        )[:5]

    ranked_hotspots = sorted(
        hotspots.values(),
        key=lambda item: (
            -item["total_findings"],
            item["repository_name"].casefold(),
            item["file_path"].casefold(),
        ),
    )[:5]

    return {
        "window_start": start.isoformat().replace("+00:00", "Z"),
        "window_end": end.isoformat().replace("+00:00", "Z"),
        "total_findings": total_findings,
        "severity_counts": severity_counts,
        "repositories": sorted(
            repository_rows.values(),
            key=lambda item: item["repository_name"].casefold(),
        ),
        "hotspots": ranked_hotspots,
    }
