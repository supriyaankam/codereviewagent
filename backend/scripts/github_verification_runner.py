"""Apply one CodeGuard patch and run the target repository's Python tests."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
from typing import Any
import xml.etree.ElementTree as ET


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.github_verification_service import sanitize_test_evidence


_MAX_PATCH_BYTES = 40_000
_MAX_RESULT_LOG_CHARS = 16_000
_MAX_JUNIT_REPORT_BYTES = 32_000_000
_MAX_REPORTED_TEST_COUNT = 1_000_000


class VerificationInputError(ValueError):
    """Raised when a candidate patch cannot be applied exactly and safely."""


def _safe_file(root: Path, raw_path: Any) -> Path:
    if not isinstance(raw_path, str) or not raw_path or "\\" in raw_path or "\x00" in raw_path:
        raise VerificationInputError("unsafe_patch_path")
    path = PurePosixPath(raw_path)
    if (
        path.is_absolute()
        or raw_path != path.as_posix()
        or any(part in {"", ".", ".."} for part in raw_path.split("/"))
    ):
        raise VerificationInputError("unsafe_patch_path")
    candidate = root
    for part in path.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise VerificationInputError("symlink_patch_path")
    resolved_root = root.resolve()
    resolved_candidate = candidate.resolve(strict=False)
    try:
        resolved_candidate.relative_to(resolved_root)
    except ValueError as exc:
        raise VerificationInputError("unsafe_patch_path") from exc
    return candidate


def apply_candidate_patch(
    root: Path,
    patch_base64: str,
    expected_patch_sha256: str,
) -> None:
    try:
        patch_bytes = base64.b64decode(patch_base64, validate=True)
    except (ValueError, TypeError) as exc:
        raise VerificationInputError("invalid_patch_encoding") from exc
    if (
        not patch_bytes
        or len(patch_bytes) > _MAX_PATCH_BYTES
        or hashlib.sha256(patch_bytes).hexdigest() != expected_patch_sha256
    ):
        raise VerificationInputError("patch_hash_mismatch")
    try:
        patch = json.loads(patch_bytes)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise VerificationInputError("invalid_patch_document") from exc
    if (
        not isinstance(patch, dict)
        or patch.get("version") != 1
        or set(patch) != {
            "version", "path", "original_sha256", "start_line", "end_line", "replacement",
        }
    ):
        raise VerificationInputError("invalid_patch_document")
    target = _safe_file(root, patch.get("path"))
    if not target.is_file():
        raise VerificationInputError("patch_target_missing")
    original_bytes = target.read_bytes()
    if hashlib.sha256(original_bytes).hexdigest() != patch.get("original_sha256"):
        raise VerificationInputError("patch_source_hash_mismatch")
    try:
        original = original_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VerificationInputError("patch_target_not_utf8") from exc

    start_line = patch.get("start_line")
    end_line = patch.get("end_line")
    replacement = patch.get("replacement")
    lines = original.splitlines(keepends=True)
    if (
        isinstance(start_line, bool)
        or not isinstance(start_line, int)
        or isinstance(end_line, bool)
        or not isinstance(end_line, int)
        or not 1 <= start_line <= end_line <= len(lines)
        or not isinstance(replacement, str)
    ):
        raise VerificationInputError("invalid_patch_range")
    updated = "".join((*lines[:start_line - 1], replacement, *lines[end_line:]))
    target.write_text(updated, encoding="utf-8", newline="")


def _python_test_root(root: Path) -> Path:
    if (root / "backend" / "tests").is_dir():
        return root
    return root


def _has_python_tests(root: Path) -> bool:
    configured = any(
        (root / name).exists()
        for name in ("pytest.ini", "tox.ini", "pyproject.toml", "setup.cfg")
    )
    test_files = any(
        path.name.startswith("test_") and path.suffix == ".py"
        for directory in (root / "tests", root / "backend" / "tests")
        if directory.is_dir()
        for path in directory.rglob("test_*.py")
    )
    root_tests = any(root.glob("test_*.py"))
    return test_files or root_tests or configured and (root / "tests").exists()


def _install_python_dependencies(root: Path, environment: dict[str, str]) -> str:
    requirements = [
        root / name
        for name in (
            "requirements.txt",
            "backend/requirements.txt",
            "requirements-dev.txt",
        )
        if (root / name).is_file()
    ]
    commands = []
    for requirements_file in requirements:
        commands.append([
            sys.executable,
            "-m",
            "pip",
            "install",
            "-r",
            str(requirements_file),
        ])
    commands.append([sys.executable, "-m", "pip", "install", "pytest"])
    output = []
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        output.extend((completed.stdout, completed.stderr))
        if completed.returncode:
            raise RuntimeError("python_test_dependencies_failed\n" + "".join(output))
    return "".join(output)


def _test_environment(root: Path) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GITHUB_", "ACTIONS_", "CODEGUARD_"))
        and key not in {"GH_TOKEN", "GITHUB_TOKEN"}
    }
    existing_pythonpath = environment.get("PYTHONPATH", "")
    target_backend = root / "backend"
    project_paths = (
        [str(target_backend), str(root)]
        if target_backend.is_dir()
        else [str(root)]
    )
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (*project_paths, existing_pythonpath) if item
    )
    environment["CI"] = "true"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _pytest_report_result(
    report_path: Path,
    return_code: int,
) -> tuple[str, int]:
    try:
        if report_path.stat().st_size > _MAX_JUNIT_REPORT_BYTES:
            return "infra_error", 0
        report = ET.parse(report_path).getroot()
    except (OSError, ET.ParseError):
        return "infra_error", 0

    test_cases = report.findall(".//testcase")
    actual_tests_total = len(test_cases)
    if not actual_tests_total:
        return ("missing" if return_code == 5 else "infra_error"), 0
    tests_total = min(actual_tests_total, _MAX_REPORTED_TEST_COUNT)

    failures = any(
        case.find("failure") is not None or case.find("error") is not None
        for case in test_cases
    )
    skipped = any(case.find("skipped") is not None for case in test_cases)
    if failures or return_code != 0:
        return "failed", tests_total
    if skipped:
        return "skipped", tests_total
    return "passed", tests_total


def run_target_tests(root: Path, timeout_seconds: int = 1_500) -> dict[str, Any]:
    if not _has_python_tests(root):
        return {
            "test_status": "missing",
            "tests_run": False,
            "tests_total": 0,
            "test_logs": "No supported Python test suite was found.",
        }
    environment = _test_environment(root)
    dependency_logs = ""
    try:
        dependency_logs = _install_python_dependencies(root, environment)
    except (OSError, RuntimeError) as exc:
        logs = str(exc)
        safe_logs, _ = sanitize_test_evidence(logs)
        return {
            "test_status": "infra_error",
            "tests_run": False,
            "tests_total": 0,
            "test_logs": safe_logs,
        }

    try:
        with tempfile.TemporaryDirectory(prefix="codeguard-pytest-") as temporary:
            report_path = Path(temporary) / "junit.xml"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "pytest",
                    "-q",
                    "--junitxml",
                    str(report_path),
                ],
                cwd=_python_test_root(root),
                env=environment,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            test_output = completed.stdout + completed.stderr
            output = dependency_logs + test_output
            status, tests_total = _pytest_report_result(
                report_path,
                completed.returncode,
            )
            return {
                "test_status": status,
                "tests_run": tests_total > 0,
                "tests_total": tests_total,
                "test_logs": output[-_MAX_RESULT_LOG_CHARS:],
            }
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + (exc.stderr or "")
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return {
            "test_status": "timed_out",
            "tests_run": False,
            "tests_total": 0,
            "test_logs": str(output)[-_MAX_RESULT_LOG_CHARS:],
        }
    except OSError as exc:
        return {
            "test_status": "infra_error",
            "tests_run": False,
            "tests_total": 0,
            "test_logs": f"Test runner could not start ({type(exc).__name__}).",
        }


def _head_sha(root: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip().lower()


def run_verification(
    *,
    root: Path,
    candidate_id: str,
    repository_id: str,
    pull_number: int,
    base_sha: str,
    head_sha: str,
    patch_sha256: str,
    patch_base64: str,
    timeout_seconds: int = 1_500,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "candidate_id": candidate_id,
        "repository_id": repository_id,
        "pull_number": pull_number,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "patch_sha256": patch_sha256,
        "conclusion": "failure",
    }
    try:
        actual_head_sha = _head_sha(root)
        if actual_head_sha != head_sha.lower():
            raise VerificationInputError("checked_out_head_sha_mismatch")
        apply_candidate_patch(root, patch_base64, patch_sha256)
    except (OSError, subprocess.SubprocessError, VerificationInputError) as exc:
        reason = str(exc) if isinstance(exc, VerificationInputError) else "verification_setup_failed"
        result.update({
            "test_status": "infra_error",
            "tests_run": False,
            "tests_total": 0,
            "test_logs": reason,
        })
        return result

    test_result = run_target_tests(root, timeout_seconds)
    result.update(test_result)
    result["conclusion"] = "success" if test_result["test_status"] == "passed" else "failure"
    return result


def main() -> int:
    root = Path(os.environ["CODEGUARD_TARGET_DIR"]).resolve()
    result_path = Path(os.environ["CODEGUARD_RESULT_PATH"])
    result = run_verification(
        root=root,
        candidate_id=os.environ["CODEGUARD_CANDIDATE_ID"],
        repository_id=os.environ["CODEGUARD_REPOSITORY_ID"],
        pull_number=int(os.environ["CODEGUARD_PULL_NUMBER"]),
        base_sha=os.environ["CODEGUARD_BASE_SHA"],
        head_sha=os.environ["CODEGUARD_HEAD_SHA"],
        patch_sha256=os.environ["CODEGUARD_PATCH_SHA256"],
        patch_base64=os.environ["CODEGUARD_PATCH_BASE64"],
    )
    result["test_logs"], _ = sanitize_test_evidence(
        str(result.get("test_logs", ""))
    )
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(
        json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    print(result["test_logs"])
    return 0 if result["conclusion"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
