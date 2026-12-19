"""Run the CodeGuard AI R2 benchmark without executing benchmark source."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DOTENV_PATH = BACKEND_ROOT / ".env"


def _load_benchmark_environment(env_path: Path = DOTENV_PATH) -> None:
    load_dotenv(dotenv_path=env_path, override=False)


_load_benchmark_environment()

from app.services.ai_reviewer import run_ai_review
from app.services.code_analyzer import analyze_code


MANIFEST_PATH = BACKEND_ROOT / "benchmarks" / "manifest.json"
REPORT_JSON_PATH = BACKEND_ROOT / "reports" / "r2-benchmark.json"
REPORT_MARKDOWN_PATH = BACKEND_ROOT / "reports" / "r2-benchmark.md"
DETECTION_RATE_TARGET = 0.70
FALSE_POSITIVE_RATE_TARGET = 0.25


def _normalized_text(value: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9_]+", str(value).casefold()))


def finding_matches_expected(issue: dict[str, Any], sample: dict[str, Any]) -> bool:
    """Match only the expected category and at least one term from every label group."""
    categories = {
        _normalized_text(category)
        for category in sample.get("expected_categories", [])
    }
    if _normalized_text(issue.get("category", "")) not in categories:
        return False

    finding_text = _normalized_text(
        " ".join(
            str(issue.get(field, ""))
            for field in ("title", "explanation", "description")
        )
    )
    padded_finding_text = f" {finding_text} "
    return all(
        any(
            f" {_normalized_text(term)} " in padded_finding_text
            for term in term_group
        )
        for term_group in sample.get("match_terms", [])
    )


def validate_ai_line_references(
    issues: list[dict[str, Any]],
    code: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Audit returned AI citations; semantic grounding remains ai_reviewer-owned."""
    source_lines = code.splitlines()
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for issue in issues:
        line = issue.get("line", issue.get("line_number"))
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            status = "invalid"
        elif line > len(source_lines):
            status = "out_of_range"
        elif not source_lines[line - 1].strip():
            status = "blank_line"
        else:
            accepted.append(issue)
            continue
        rejected.append({"issue": issue, "line_status": status})

    return accepted, rejected


def calculate_metrics(
    samples: list[dict[str, Any]],
    predictions: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    outcomes: dict[str, dict[str, Any]] = {}

    for sample in samples:
        findings = predictions[sample["id"]]
        if sample["is_buggy"]:
            matched = [
                issue for issue in findings
                if finding_matches_expected(issue, sample)
            ]
            predicted_bug = bool(matched)
            counts["tp" if predicted_bug else "fn"] += 1
            unmatched = [
                issue for issue in findings
                if issue not in matched
            ]
        else:
            matched = []
            predicted_bug = bool(findings)
            counts["fp" if predicted_bug else "tn"] += 1
            unmatched = findings

        outcomes[sample["id"]] = {
            "predicted_bug": predicted_bug,
            "matched_findings": matched,
            "unmatched_findings": unmatched,
        }

    positives = counts["tp"] + counts["fn"]
    negatives = counts["fp"] + counts["tn"]
    return {
        "tp": counts["tp"],
        "fp": counts["fp"],
        "tn": counts["tn"],
        "fn": counts["fn"],
        "detection_rate": counts["tp"] / positives if positives else None,
        "false_positive_rate": counts["fp"] / negatives if negatives else None,
        "bug_samples": positives,
        "clean_samples": negatives,
        "outcomes": outcomes,
    }


def _validate_manifest(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    samples = manifest.get("samples")
    if not isinstance(samples, list):
        raise ValueError("Benchmark manifest must contain a samples array.")

    sample_ids: set[str] = set()
    buggy_count = 0
    clean_count = 0
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("Every benchmark sample must be an object.")
        sample_id = sample.get("id")
        if not isinstance(sample_id, str) or not sample_id:
            raise ValueError("Every benchmark sample must have a non-empty id.")
        if sample_id in sample_ids:
            raise ValueError(f"Duplicate benchmark sample id: {sample_id}")
        sample_ids.add(sample_id)
        if not isinstance(sample.get("code"), str) or not sample["code"]:
            raise ValueError(f"Sample {sample_id} must have non-empty source code.")
        if not isinstance(sample.get("language"), str) or not sample["language"]:
            raise ValueError(f"Sample {sample_id} must specify a language.")
        if sample.get("is_buggy") is True:
            buggy_count += 1
            if not sample.get("bug_category") or not sample.get("ground_truth"):
                raise ValueError(f"Bug sample {sample_id} is missing its ground truth.")
            if not sample.get("expected_categories") or not sample.get("match_terms"):
                raise ValueError(f"Bug sample {sample_id} is missing matching labels.")
        elif sample.get("is_buggy") is False:
            clean_count += 1
        else:
            raise ValueError(f"Sample {sample_id} must set is_buggy to a boolean.")

    if buggy_count < 30 or clean_count < 30:
        raise ValueError(
            f"Benchmark needs at least 30 buggy and 30 clean samples; "
            f"found {buggy_count} buggy and {clean_count} clean."
        )
    return samples


def _package_version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _target_evaluation(
    metrics: dict[str, Any],
    *,
    unavailable_status: str | None = None,
) -> dict[str, Any]:
    if unavailable_status:
        return {
            "detection_target_met": None,
            "false_positive_target_met": None,
            "status": unavailable_status,
        }

    detection_rate = metrics["detection_rate"]
    false_positive_rate = metrics["false_positive_rate"]
    if detection_rate is None or false_positive_rate is None:
        return {
            "detection_target_met": None,
            "false_positive_target_met": None,
            "status": "inconclusive_no_samples",
        }

    detection_met = detection_rate >= DETECTION_RATE_TARGET
    false_positive_met = false_positive_rate <= FALSE_POSITIVE_RATE_TARGET
    return {
        "detection_target_met": detection_met,
        "false_positive_target_met": false_positive_met,
        "status": (
            "met" if detection_met and false_positive_met
            else "not_met"
        ),
    }


def _git_revision() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=BACKEND_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def run_benchmark(
    *,
    manifest_path: Path = MANIFEST_PATH,
    include_ai: bool = True,
    analyzer: Callable[[str, str], dict[str, Any]] = analyze_code,
    ai_reviewer: Callable[[str, str, str, list[dict[str, Any]]], dict[str, Any]] = run_ai_review,
) -> dict[str, Any]:
    raw_manifest = manifest_path.read_bytes()
    manifest = json.loads(raw_manifest)
    samples = _validate_manifest(manifest)

    static_predictions: dict[str, list[dict[str, Any]]] = {}
    combined_predictions: dict[str, list[dict[str, Any]]] = {}
    available_ai_predictions: dict[str, list[dict[str, Any]]] = {}
    ai_available_samples: list[dict[str, Any]] = []
    sample_results: list[dict[str, Any]] = []
    line_audit: Counter[str] = Counter()

    for sample in samples:
        static_result = analyzer(sample["language"], sample["code"])
        static_issues = static_result.get("issues", [])
        if not isinstance(static_issues, list):
            raise ValueError(f"Analyzer returned invalid issues for {sample['id']}.")

        if include_ai:
            ai_result = ai_reviewer(
                sample["code"],
                sample["language"],
                f"CodeGuard R2 benchmark: {sample['id']}",
                static_issues,
            )
            ai_available = ai_result.get("ai_available") is True
            ai_issues = ai_result.get("issues", [])
            if not isinstance(ai_issues, list):
                raise ValueError(f"AI reviewer returned invalid issues for {sample['id']}.")
            valid_ai_issues, rejected_ai_issues = validate_ai_line_references(
                ai_issues,
                sample["code"],
            )
            line_audit["returned"] += len(ai_issues)
            line_audit["valid"] += len(valid_ai_issues)
            for rejected in rejected_ai_issues:
                line_audit[rejected["line_status"]] += 1
            combined_issues = [*static_issues, *valid_ai_issues]
            if ai_available:
                available_ai_predictions[sample["id"]] = valid_ai_issues
                ai_available_samples.append(sample)
            ai_status = "available" if ai_available else "unavailable"
            fallback_reason = ai_result.get("fallback_reason")
            failure_category = ai_result.get("failure_category")
        else:
            ai_result = None
            ai_issues = []
            valid_ai_issues = []
            rejected_ai_issues = []
            combined_issues = list(static_issues)
            ai_status = "not_run"
            fallback_reason = None
            failure_category = None

        static_predictions[sample["id"]] = list(static_issues)
        combined_predictions[sample["id"]] = combined_issues
        sample_results.append({
            "id": sample["id"],
            "is_buggy": sample["is_buggy"],
            "bug_category": sample.get("bug_category"),
            "ground_truth": sample.get("ground_truth"),
            "language": sample["language"],
            "ai_status": ai_status,
            "fallback_reason": fallback_reason,
            "failure_category": failure_category,
            "static_finding_count": len(static_issues),
            "ai_finding_count": len(ai_issues),
            "ai_valid_finding_count": len(valid_ai_issues),
            "ai_line_rejections": rejected_ai_issues,
            "findings": {
                "static_only": static_issues,
                "ai_only": valid_ai_issues,
                "ai_plus_static": combined_issues,
            },
        })

    static_metrics = calculate_metrics(samples, static_predictions)
    combined_metrics = calculate_metrics(samples, combined_predictions)
    ai_only_metrics = calculate_metrics(ai_available_samples, available_ai_predictions)
    ai_statuses = Counter(result["ai_status"] for result in sample_results)
    ai_target_status = (
        "inconclusive_ai_unavailable"
        if ai_statuses["unavailable"] == len(samples)
        else "inconclusive_ai_not_run"
        if ai_statuses["not_run"] == len(samples)
        else "inconclusive_partial_ai_availability"
        if ai_statuses["unavailable"] or ai_statuses["not_run"]
        else None
    )

    return {
        "report_schema_version": 1,
        "benchmark": {
            "name": "CodeGuard AI R2",
            "manifest": manifest_path.name,
            "manifest_sha256": hashlib.sha256(raw_manifest).hexdigest(),
            "sample_count": len(samples),
            "buggy_sample_count": sum(sample["is_buggy"] for sample in samples),
            "clean_sample_count": sum(not sample["is_buggy"] for sample in samples),
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "submitted_source_executed": False,
            "matching_policy": (
                "Buggy samples count as detected only when a finding category matches "
                "an expected category and every configured bug-specific term group matches "
                "the finding title or explanation. Findings on clean samples count as "
                "sample-level false positives."
            ),
            "targets": {
                "detection_rate_min": DETECTION_RATE_TARGET,
                "false_positive_rate_max": FALSE_POSITIVE_RATE_TARGET,
            },
            "target_evaluation": {
                "static_only": _target_evaluation(static_metrics),
                "ai_plus_static": _target_evaluation(
                    combined_metrics,
                    unavailable_status=ai_target_status,
                ),
                "ai_only_available_samples": _target_evaluation(
                    ai_only_metrics,
                    unavailable_status=ai_target_status,
                ),
            },
        },
        "environment": {
            "python": platform.python_version(),
            "git_revision": _git_revision(),
            "packages": {
                "pylint": _package_version("pylint"),
                "bandit": _package_version("bandit"),
                "tree-sitter-language-pack": _package_version("tree-sitter-language-pack"),
            },
            "ai_provider_order": ["Groq", "Gemini fallback"],
        },
        "metrics": {
            "static_only": static_metrics,
            "ai_plus_static": combined_metrics,
            "ai_only_available_samples": ai_only_metrics,
            "ai_availability": {
                "available": ai_statuses["available"],
                "unavailable": ai_statuses["unavailable"],
                "not_run": ai_statuses["not_run"],
                "unavailable_is_not_ai_success": True,
            },
            "ai_line_reference_audit": {
                "status": (
                    "not_measurable_no_ai_findings"
                    if line_audit["returned"] == 0
                    else "measured"
                ),
                "denominator_ai_findings_returned": line_audit["returned"],
                "returned_findings": line_audit["returned"],
                "valid_existing_nonblank_lines": line_audit["valid"],
                "valid_line_rate": (
                    line_audit["valid"] / line_audit["returned"]
                    if line_audit["returned"]
                    else None
                ),
                "invalid_line_values": line_audit["invalid"],
                "out_of_range_lines": line_audit["out_of_range"],
                "blank_source_lines": line_audit["blank_line"],
                "semantic_grounding_owner": "app.services.ai_reviewer",
            },
        },
        "samples": sample_results,
    }


def render_markdown(report: dict[str, Any]) -> str:
    metrics = report["metrics"]
    lines = [
        "# CodeGuard AI R2 Benchmark",
        "",
        f"- Generated (UTC): {report['benchmark']['generated_at_utc']}",
        f"- Dataset SHA-256: `{report['benchmark']['manifest_sha256']}`",
        f"- Samples: {report['benchmark']['sample_count']} "
        f"({report['benchmark']['buggy_sample_count']} buggy, "
        f"{report['benchmark']['clean_sample_count']} clean)",
        "- Benchmark source execution: disabled",
        "",
        "## Results",
        "",
        "| Approach | TP | FP | TN | FN | Detection rate | False-positive rate |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    for key, label in (
        ("static_only", "Static analysis only"),
        ("ai_plus_static", "AI + static (static fallback retained)"),
    ):
        result = metrics[key]
        lines.append(
            f"| {label} | {result['tp']} | {result['fp']} | {result['tn']} | "
            f"{result['fn']} | {_percentage(result['detection_rate'])} | "
            f"{_percentage(result['false_positive_rate'])} |"
        )

    target_evaluation = report["benchmark"]["target_evaluation"]
    lines.extend([
        "",
        "R2 targets: detection rate >= 70%; false-positive rate <= 25%. "
        f"Static-only target status: {target_evaluation['static_only']['status']}. "
        f"AI + static target status: {target_evaluation['ai_plus_static']['status']}.",
    ])

    ai_only = metrics["ai_only_available_samples"]
    lines.extend([
        "",
        "### AI availability and AI-only metrics",
        "",
        f"- AI available: {metrics['ai_availability']['available']}",
        f"- AI unavailable: {metrics['ai_availability']['unavailable']}",
        f"- AI not run: {metrics['ai_availability']['not_run']}",
        "- Unavailable AI results are excluded from AI-only metrics and are never "
        "counted as AI detections. AI + static retains the analyzer findings on fallback.",
        f"- AI-only, available samples: TP={ai_only['tp']}, FP={ai_only['fp']}, "
        f"TN={ai_only['tn']}, FN={ai_only['fn']}; detection "
        f"{_percentage(ai_only['detection_rate'])}; false-positive "
        f"{_percentage(ai_only['false_positive_rate'])}.",
        "",
        "### AI line-reference audit",
        "",
        f"- Status: {metrics['ai_line_reference_audit']['status']}",
        f"- Audit denominator (returned AI findings): "
        f"{metrics['ai_line_reference_audit']['denominator_ai_findings_returned']}",
        f"- Existing, nonblank source lines: "
        f"{metrics['ai_line_reference_audit']['valid_existing_nonblank_lines']} "
        f"({_percentage(metrics['ai_line_reference_audit']['valid_line_rate'])})",
        f"- Invalid line values: {metrics['ai_line_reference_audit']['invalid_line_values']}",
        f"- Out-of-range lines: {metrics['ai_line_reference_audit']['out_of_range_lines']}",
        f"- Blank source lines: {metrics['ai_line_reference_audit']['blank_source_lines']}",
        "- Semantic grounding uses the existing `app.services.ai_reviewer` validator; "
        "the benchmark only audits the returned line reference.",
        "",
        "## Per-sample outcomes",
        "",
        "| Sample | Truth | AI status | Static findings | AI findings | Static match | AI + static match |",
        "|---|---|---|---:|---:|---|---|",
    ])
    for sample in report["samples"]:
        static_match = metrics["static_only"]["outcomes"][sample["id"]]["predicted_bug"]
        combined_match = metrics["ai_plus_static"]["outcomes"][sample["id"]]["predicted_bug"]
        lines.append(
            f"| {sample['id']} | {'bug' if sample['is_buggy'] else 'clean'} | "
            f"{sample['ai_status']} | {sample['static_finding_count']} | "
            f"{sample['ai_valid_finding_count']} | {'yes' if static_match else 'no'} | "
            f"{'yes' if combined_match else 'no'} |"
        )

    lines.extend([
        "",
        "## Reproduction",
        "",
        "Run from `backend` with `python -m scripts.run_benchmark`. "
        "This calls the configured AI reviewer and may use Groq, then Gemini fallback.",
        "",
    ])
    return "\n".join(lines)


def _percentage(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--static-only",
        action="store_true",
        help="Skip AI requests; AI+static comparison is then the static fallback.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=MANIFEST_PATH,
        help="Path to a compatible labeled JSON manifest.",
    )
    parser.add_argument(
        "--json-output",
        type=Path,
        default=REPORT_JSON_PATH,
        help="Where to write the machine-readable report.",
    )
    parser.add_argument(
        "--markdown-output",
        type=Path,
        default=REPORT_MARKDOWN_PATH,
        help="Where to write the Markdown report.",
    )
    args = parser.parse_args(argv)

    report = run_benchmark(
        manifest_path=args.manifest,
        include_ai=not args.static_only,
    )
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    args.markdown_output.write_text(render_markdown(report), encoding="utf-8")

    print(f"JSON report: {args.json_output}")
    print(f"Markdown report: {args.markdown_output}")
    for key, label in (
        ("static_only", "Static only"),
        ("ai_plus_static", "AI + static"),
    ):
        result = report["metrics"][key]
        print(
            f"{label}: TP={result['tp']} FP={result['fp']} TN={result['tn']} "
            f"FN={result['fn']} detection={_percentage(result['detection_rate'])} "
            f"FPR={_percentage(result['false_positive_rate'])}"
        )
    availability = report["metrics"]["ai_availability"]
    print(
        f"AI availability: {availability['available']} available, "
        f"{availability['unavailable']} unavailable, {availability['not_run']} not run"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
