
"""
CodeGuard AI - Custom Sample Evaluation

Evaluates labelled source-code samples using:
1. Static analysis
2. AI-only analysis
3. Combined static + AI analysis

IMPORTANT:
Submitted source code is read as text and is NEVER executed.
The official R2 benchmark files are not modified.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


# Load backend/.env before importing AI provider services.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / ".env", override=False)

from app.services.ai_reviewer import run_ai_review
from app.services.code_analyzer import analyze_code
from scripts.run_benchmark import validate_ai_line_references


def normalize_text(value: Any) -> str:
    """Normalize text for ground-truth matching."""
    return " ".join(re.findall(r"[a-z0-9_]+", str(value).casefold()))


def finding_matches_expected(
    issue: dict[str, Any],
    sample: dict[str, Any],
) -> bool:
    """Match a finding against the sample's expected category and terms."""

    categories = {
        normalize_text(category)
        for category in sample.get("expected_categories", [])
    }

    issue_category = normalize_text(issue.get("category", ""))

    if issue_category not in categories:
        return False

    finding_text = normalize_text(
        " ".join(
            str(issue.get(field, ""))
            for field in ("title", "explanation", "description")
        )
    )

    padded_text = f" {finding_text} "

    return all(
        any(
            f" {normalize_text(term)} " in padded_text
            for term in term_group
        )
        for term_group in sample.get("match_terms", [])
    )


def is_actionable_finding(issue: dict[str, Any]) -> bool:
    """
    Exclude informational findings from bug-detection metrics.

    All original findings are still retained in the JSON report.
    """
    severity = normalize_text(issue.get("severity", ""))
    return severity != "info"


def calculate_custom_metrics(
    samples: list[dict[str, Any]],
    predictions: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """
    Calculate custom evaluation metrics.

    Buggy sample:
        TP if at least one finding matches its expected ground truth.
        FN otherwise.

    Clean sample:
        FP if at least one actionable finding exists.
        TN otherwise.

    Informational findings do not count as bug detections.
    """

    tp = 0
    fp = 0
    tn = 0
    fn = 0

    outcomes = []

    for sample in samples:
        sample_id = sample["id"]

        all_findings = predictions.get(sample_id, [])

        if not isinstance(all_findings, list):
            all_findings = []

        actionable_findings = [
            issue
            for issue in all_findings
            if isinstance(issue, dict) and is_actionable_finding(issue)
        ]

        informational_findings = [
            issue
            for issue in all_findings
            if isinstance(issue, dict) and not is_actionable_finding(issue)
        ]

        if sample["is_buggy"]:
            matched_findings = [
                issue
                for issue in actionable_findings
                if finding_matches_expected(issue, sample)
            ]

            unmatched_findings = [
                issue
                for issue in actionable_findings
                if not finding_matches_expected(issue, sample)
            ]

            predicted_bug = bool(matched_findings)

            if predicted_bug:
                tp += 1
            else:
                fn += 1

        else:
            matched_findings = []
            unmatched_findings = actionable_findings

            predicted_bug = bool(actionable_findings)

            if predicted_bug:
                fp += 1
            else:
                tn += 1

        outcomes.append({
            "sample_id": sample_id,
            "is_buggy": sample["is_buggy"],
            "predicted_bug": predicted_bug,
            "matched_findings": matched_findings,
            "unmatched_findings": unmatched_findings,
            "informational_findings_excluded_from_metrics": (
                informational_findings
            ),
        })

    detection_rate = (
        tp / (tp + fn)
        if (tp + fn) > 0
        else None
    )

    false_positive_rate = (
        fp / (fp + tn)
        if (fp + tn) > 0
        else None
    )

    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "sample_count": len(samples),
        "buggy_sample_count": sum(
            sample["is_buggy"] for sample in samples
        ),
        "clean_sample_count": sum(
            not sample["is_buggy"] for sample in samples
        ),
        "detection_rate": detection_rate,
        "false_positive_rate": false_positive_rate,
        "outcomes": outcomes,
    }


def load_samples(
    source_path: Path,
    labels_path: Path,
) -> tuple[list[dict[str, Any]], str]:

    source = source_path.read_text(encoding="utf-8-sig")
    lines = source.splitlines()

    labels = json.loads(labels_path.read_text(encoding="utf-8"))

    language = labels.get("language", "python")

    if not isinstance(language, str) or not language.strip():
        raise ValueError("The language field must be a non-empty string.")

    language = language.strip().lower()

    raw_samples = labels.get("samples", [])

    if not isinstance(raw_samples, list) or not raw_samples:
        raise ValueError("The labels file must contain a non-empty samples list.")

    samples = []
    used_ids = set()

    for item in raw_samples:

        sample_id = str(item["id"])

        if sample_id in used_ids:
            raise ValueError(f"Duplicate sample ID: {sample_id}")

        used_ids.add(sample_id)

        start_line = item["start_line"]
        end_line = item["end_line"]

        if (
            not isinstance(start_line, int)
            or isinstance(start_line, bool)
            or not isinstance(end_line, int)
            or isinstance(end_line, bool)
        ):
            raise ValueError(f"Invalid line range for sample: {sample_id}")

        if start_line < 1 or end_line < start_line or end_line > len(lines):
            raise ValueError(
                f"Invalid line range for {sample_id}: "
                f"{start_line}-{end_line}. "
                f"Source has {len(lines)} lines."
            )

        if not isinstance(item.get("is_buggy"), bool):
            raise ValueError(
                f"is_buggy must be true or false for sample: {sample_id}"
            )

        if item["is_buggy"]:
            if not item.get("expected_categories") or not item.get("match_terms"):
                raise ValueError(
                    f"Bug sample {sample_id} needs expected categories "
                    "and match terms."
                )

        sample_code = "\n".join(
            lines[start_line - 1:end_line]
        ) + "\n"

        sample = dict(item)
        sample["id"] = sample_id
        sample["language"] = language
        sample["code"] = sample_code

        samples.append(sample)

    return samples, language


def show_metrics(name: str, metrics: dict[str, Any]) -> None:

    print(f"\n========== {name} ==========")
    print(f"TP: {metrics['tp']}")
    print(f"FP: {metrics['fp']}")
    print(f"TN: {metrics['tn']}")
    print(f"FN: {metrics['fn']}")

    detection = metrics.get("detection_rate")
    false_positive = metrics.get("false_positive_rate")

    if detection is None:
        print("Detection Rate: Not measurable")
    else:
        print(f"Detection Rate: {detection * 100:.2f}%")

    if false_positive is None:
        print("False Positive Rate: Not measurable")
    else:
        print(f"False Positive Rate: {false_positive * 100:.2f}%")


def run_evaluation(
    samples: list[dict[str, Any]],
    language: str,
    include_ai: bool = True,
) -> dict[str, Any]:

    static_predictions = {}
    ai_predictions = {}
    combined_predictions = {}

    available_samples = []
    ai_statuses = Counter()
    sample_results = []

    for sample in samples:

        sample_id = sample["id"]
        code = sample["code"]

        print(f"\nEvaluating sample: {sample_id}")

        # 1. Static analysis
        static_result = analyze_code(
            language=language,
            code=code,
        )

        if static_result.get("supported") is not True:
            raise RuntimeError(
                f"Static analyzer does not support language: {language}"
            )

        static_issues = static_result.get("issues", [])

        if not isinstance(static_issues, list):
            raise RuntimeError(
                f"Static analyzer returned invalid findings for {sample_id}"
            )

        # 2. AI analysis
        ai_available = False
        ai_issues = []
        valid_ai_issues = []
        rejected_ai_issues = []
        fallback_reason = None
        failure_category = None

        if include_ai:
            try:
                ai_result = run_ai_review(
                    code=code,
                    language=language,
                    project_name=f"Custom evaluation: {sample_id}",
                    static_issues=static_issues,
                )

                ai_available = ai_result.get("ai_available") is True
                ai_issues = ai_result.get("issues", [])

                fallback_reason = ai_result.get("fallback_reason")
                failure_category = ai_result.get("failure_category")

                if not isinstance(ai_issues, list):
                    ai_issues = []

                if ai_available:
                    valid_ai_issues, rejected_ai_issues = (
                        validate_ai_line_references(ai_issues, code)
                    )

                    available_samples.append(sample)
                    ai_predictions[sample_id] = valid_ai_issues

                    status = "available"
                else:
                    status = "unavailable"

            except Exception as exc:
                status = "unavailable"
                fallback_reason = str(exc)
                ai_available = False

        else:
            status = "not_run"

        ai_statuses[status] += 1

        # 3. Combined analysis
        # Do not count fallback findings as independent AI findings.
        if ai_available:
            combined_issues = [
                *static_issues,
                *valid_ai_issues,
            ]
        else:
            combined_issues = list(static_issues)

        static_predictions[sample_id] = static_issues
        combined_predictions[sample_id] = combined_issues

        sample_results.append({
            "id": sample_id,
            "is_buggy": sample["is_buggy"],
            "source_line_range": {
                "start": sample["start_line"],
                "end": sample["end_line"],
            },
            "static_finding_count": len(static_issues),
            "static_findings": static_issues,
            "ai_available": ai_available,
            "ai_status": status,
            "ai_finding_count": len(ai_issues),
            "ai_findings": ai_issues,
            "ai_valid_finding_count": len(valid_ai_issues),
            "ai_valid_findings": valid_ai_issues,
            "ai_rejected_line_count": len(rejected_ai_issues),
            "ai_rejected_findings": rejected_ai_issues,
            "combined_finding_count": len(combined_issues),
            "combined_findings": combined_issues,
            "fallback_reason": fallback_reason,
            "failure_category": failure_category,
        })

        print(f"  Static findings: {len(static_issues)}")
        print(f"  AI status: {status}")
        print(f"  Valid AI findings: {len(valid_ai_issues)}")
        print(f"  Combined findings: {len(combined_issues)}")

    # Calculate metrics using the custom evaluator.
    # The official R2 benchmark implementation is not changed.
    static_metrics = calculate_custom_metrics(
        samples,
        static_predictions,
    )

    combined_metrics = calculate_custom_metrics(
        samples,
        combined_predictions,
    )

    ai_metrics = None

    if available_samples:
        ai_metrics = calculate_custom_metrics(
            available_samples,
            ai_predictions,
        )

    if not include_ai:
        availability_status = "not_run"
    elif len(available_samples) == len(samples):
        availability_status = "available"
    elif len(available_samples) > 0:
        availability_status = "partial"
    else:
        availability_status = "unavailable"

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "language": language,
        "sample_count": len(samples),
        "buggy_sample_count": sum(
            sample["is_buggy"] for sample in samples
        ),
        "clean_sample_count": sum(
            not sample["is_buggy"] for sample in samples
        ),
        "submitted_source_executed": False,
        "matching_policy": (
            "Buggy samples require an expected category and matching terms. "
            "Informational findings are excluded from metrics. "
            "Clean samples are false positives only when actionable "
            "findings are present. All findings are retained in the report."
        ),
        "metrics": {
            "static_only": static_metrics,
            "ai_only_available_samples": ai_metrics,
            "ai_plus_static": combined_metrics,
        },
        "ai_availability": {
            "available": len(available_samples),
            "unavailable": ai_statuses["unavailable"],
            "not_run": ai_statuses["not_run"],
            "status": availability_status,
            "unavailable_is_not_ai_success": True,
        },
        "sample_results": sample_results,
    }

    return report


def main() -> int:

    parser = argparse.ArgumentParser(
        description="Evaluate custom labelled samples using CodeGuard AI."
    )

    parser.add_argument(
        "--source",
        required=True,
        help="Path to the source-code test file.",
    )

    parser.add_argument(
        "--ground-truth",
        required=True,
        help="Path to the JSON labels file.",
    )

    parser.add_argument(
        "--output",
        help="Optional path for the JSON evaluation report.",
    )

    parser.add_argument(
        "--static-only",
        action="store_true",
        help="Run static analysis without calling AI providers.",
    )

    args = parser.parse_args()

    source_path = Path(args.source).resolve()
    labels_path = Path(args.ground_truth).resolve()

    if not source_path.is_file():
        print(f"ERROR: Source file not found: {source_path}")
        return 1

    if not labels_path.is_file():
        print(f"ERROR: Ground-truth file not found: {labels_path}")
        return 1

    try:
        samples, language = load_samples(
            source_path,
            labels_path,
        )

        print("\nCodeGuard AI Custom Evaluation")
        print("--------------------------------")
        print(f"Source file: {source_path.name}")
        print(f"Language: {language}")
        print(f"Samples: {len(samples)}")
        print("Submitted source executed: NO")
        print("Metric policy: Informational findings excluded")

        report = run_evaluation(
            samples=samples,
            language=language,
            include_ai=not args.static_only,
        )

        metrics = report["metrics"]

        show_metrics(
            "STATIC-ONLY RESULTS",
            metrics["static_only"],
        )

        if metrics["ai_only_available_samples"] is not None:
            show_metrics(
                "AI-ONLY RESULTS (AVAILABLE AI SAMPLES)",
                metrics["ai_only_available_samples"],
            )
        elif args.static_only:
            print("\nAI-only metrics: Not run (--static-only selected).")
        else:
            print("\nAI-only metrics: Not measurable (AI unavailable).")

        show_metrics(
            "COMBINED RESULTS",
            metrics["ai_plus_static"],
        )

        availability = report["ai_availability"]

        print("\n========== AI AVAILABILITY ==========")
        print(f"Available: {availability['available']}")
        print(f"Unavailable: {availability['unavailable']}")
        print(f"Not run: {availability['not_run']}")
        print(f"Status: {availability['status']}")

        output_path = (
            Path(args.output).resolve()
            if args.output
            else source_path.with_name(
                source_path.stem + ".codeguard-report.json"
            )
        )

        output_path.write_text(
            json.dumps(report, indent=2, default=str),
            encoding="utf-8",
        )

        print(f"\nJSON report saved to: {output_path}")

        return 0

    except Exception as exc:
        print(f"\nEVALUATION ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
