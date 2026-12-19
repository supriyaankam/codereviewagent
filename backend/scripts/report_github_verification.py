"""Sign and submit results from a completed, unprivileged verification run."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.github_verification_service import (
    sign_verification_result,
    sanitize_test_evidence,
)


_RUN_TITLE = re.compile(r"^CodeGuard verification: (candidate-[a-f0-9]{32})$")
_CONCLUSIONS = {
    "success", "failure", "cancelled", "timed_out", "skipped",
    "action_required", "neutral", "stale", "startup_failure",
}
_SHA = re.compile(r"^[0-9a-fA-F]{40,64}$")
_PATCH_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REPOSITORY_ID = re.compile(r"^[1-9][0-9]{0,19}$")
_MAX_RESULT_BYTES = 64_000
_MAX_TEST_COUNT = 1_000_000
_TEST_STATUSES = {
    "passed", "failed", "skipped", "cancelled", "timed_out", "missing", "infra_error",
}


def _read_candidate_result(result_path: Path) -> dict | None:
    try:
        with result_path.open("rb") as result_file:
            raw_result = result_file.read(_MAX_RESULT_BYTES + 1)
    except OSError:
        return None
    if len(raw_result) > _MAX_RESULT_BYTES:
        return None
    try:
        result = json.loads(raw_result)
    except (UnicodeDecodeError, ValueError):
        return None
    return result if isinstance(result, dict) else None


def _valid_candidate_result(result: dict | None, candidate_id: str) -> bool:
    if result is None:
        return False
    return (
        result.get("candidate_id") == candidate_id
        and isinstance(result.get("repository_id"), str)
        and _REPOSITORY_ID.fullmatch(result["repository_id"]) is not None
        and isinstance(result.get("pull_number"), int)
        and not isinstance(result.get("pull_number"), bool)
        and result["pull_number"] > 0
        and isinstance(result.get("base_sha"), str)
        and _SHA.fullmatch(result["base_sha"]) is not None
        and isinstance(result.get("head_sha"), str)
        and _SHA.fullmatch(result["head_sha"]) is not None
        and isinstance(result.get("patch_sha256"), str)
        and _PATCH_SHA256.fullmatch(result["patch_sha256"]) is not None
        and isinstance(result.get("test_status"), str)
        and result["test_status"] in _TEST_STATUSES
        and isinstance(result.get("tests_run"), bool)
        and isinstance(result.get("tests_total"), int)
        and not isinstance(result.get("tests_total"), bool)
        and result["tests_total"] >= 0
        and isinstance(result.get("test_logs"), str)
    )


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def build_signed_result(
    event: dict,
    result_path: Path,
) -> tuple[str, dict]:
    run = event.get("workflow_run")
    if not isinstance(run, dict):
        raise ValueError("workflow_run metadata is missing")
    match = _RUN_TITLE.fullmatch(str(run.get("display_title", "")))
    if not match:
        raise ValueError("workflow display title does not contain a valid candidate ID")
    candidate_id = match.group(1)
    run_id = run.get("id")
    attempt = run.get("run_attempt")
    conclusion = run.get("conclusion")
    if (
        isinstance(run_id, bool)
        or not isinstance(run_id, int)
        or run_id <= 0
        or isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or attempt <= 0
        or not isinstance(conclusion, str)
        or conclusion not in _CONCLUSIONS
    ):
        raise ValueError("workflow run result metadata is invalid")

    candidate_result = _read_candidate_result(result_path)
    artifact_valid = _valid_candidate_result(candidate_result, candidate_id)
    logs = candidate_result.get("test_logs", "") if candidate_result else ""
    if not isinstance(logs, str):
        logs = ""
    tests_run = candidate_result.get("tests_run") if candidate_result else False
    if not isinstance(tests_run, bool):
        tests_run = False
    tests_total = candidate_result.get("tests_total") if candidate_result else 0
    if isinstance(tests_total, bool) or not isinstance(tests_total, int) or tests_total < 0:
        tests_total = 0
    tests_total = min(tests_total, _MAX_TEST_COUNT)

    if conclusion == "success":
        status = "passed" if artifact_valid else "missing"
    elif conclusion == "failure":
        status = "failed"
    elif conclusion in {"cancelled", "timed_out", "skipped"}:
        status = conclusion
    else:
        status = "infra_error"

    evidence, _ = sanitize_test_evidence(logs)
    result = {
        **{
            key: candidate_result[key]
            for key in (
                "repository_id", "pull_number", "base_sha", "head_sha", "patch_sha256",
            )
            if artifact_valid and candidate_result is not None and key in candidate_result
        },
        "candidate_id": candidate_id,
        "workflow_run_id": run_id,
        "workflow_attempt": attempt,
        "conclusion": conclusion,
        "artifact_valid": artifact_valid,
        "test_status": status,
        "tests_run": tests_run,
        "tests_total": tests_total,
        "test_logs": evidence,
    }
    return candidate_id, result


def submit_result(
    candidate_id: str,
    result: dict,
    endpoint: str,
    secret: str,
) -> None:
    parsed_endpoint = urlsplit(endpoint)
    if (
        parsed_endpoint.scheme != "https"
        or not parsed_endpoint.hostname
        or parsed_endpoint.username is not None
        or parsed_endpoint.password is not None
    ):
        raise ValueError("The verification result endpoint must use HTTPS.")
    signature = sign_verification_result(result, secret)
    body = json.dumps(
        result,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    url = endpoint.rstrip("/") + "/" + quote(candidate_id, safe="") + "/results"
    request = Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-CodeGuard-Signature": signature,
        },
        method="POST",
    )
    try:
        with build_opener(_RejectRedirects).open(request, timeout=30) as response:
            response_body = response.read()
    except (HTTPError, URLError, TimeoutError) as exc:
        raise RuntimeError("The backend did not accept the verification result.") from exc
    try:
        payload = json.loads(response_body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("The backend returned an invalid verification response.") from exc
    if not isinstance(payload, dict) or payload.get("candidate_id") != candidate_id:
        raise RuntimeError("The backend returned an invalid verification response.")


def main() -> int:
    event_path = Path(os.environ["GITHUB_EVENT_PATH"])
    result_path = Path(os.environ["CODEGUARD_RESULT_PATH"])
    event = json.loads(event_path.read_text(encoding="utf-8"))
    endpoint = os.environ.get("CODEGUARD_VERIFICATION_URL", "").strip()
    secret = os.environ.get("CODEGUARD_VERIFICATION_SECRET", "").strip()
    if not endpoint or not secret:
        print("Verification reporting is not configured.", file=sys.stderr)
        return 2
    try:
        candidate_id, result = build_signed_result(event, result_path)
        submit_result(candidate_id, result, endpoint, secret)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Verification result reporting failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    print(f"Submitted verification result for {candidate_id}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
