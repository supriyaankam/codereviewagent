
"""Measure static and AI review performance on a reproducible 300-line sample."""

import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent

# Load backend environment variables without displaying their values.
load_dotenv(BACKEND_DIR / ".env")

# Select a provider for this benchmark only.
# Set CODEGUARD_BENCHMARK_PROVIDER=gemini to disable Groq.
SELECTED_PROVIDER = os.getenv(
    "CODEGUARD_BENCHMARK_PROVIDER", "default"
).strip().lower()

if SELECTED_PROVIDER == "gemini":
    os.environ["GROQ_API_KEY"] = ""

sys.path.insert(0, str(BACKEND_DIR))

from app.services.code_analyzer import analyze_code
from app.services.ai_reviewer import run_ai_review


RUNS = 3
SAMPLE_LINES = 300
TARGET_SECONDS = 60


def create_sample():
    """Generate exactly 300 lines of valid Python source."""
    lines = []

    for index in range(30):
        suffix = f"{index:02d}"

        lines.extend([
            f"def process_batch_{suffix}(items):",
            "    total = 0",
            "    count = 0",
            "    for item in items:",
            "        if item is None:",
            "            continue",
            "        total += item",
            "        count += 1",
            "    average = total / count if count else 0",
            '    return {"total": total, "average": average}',
        ])

    code = "\n".join(lines)

    if len(code.splitlines()) != SAMPLE_LINES:
        raise RuntimeError(
            "Benchmark sample is not exactly 300 lines."
        )

    return code


def git_revision():
    """Return the current Git revision when available."""
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_DIR,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()

    except (OSError, subprocess.CalledProcessError):
        return None


def average(values):
    return round(statistics.mean(values), 3) if values else None


def maximum(values):
    return round(max(values), 3) if values else None


def main():
    code = create_sample()

    static_times = []
    ai_times = []
    combined_times = []

    run_results = []
    ai_availability = []

    ai_configured = bool(
        os.getenv("GROQ_API_KEY", "").strip()
        or os.getenv("GEMINI_API_KEY", "").strip()
    )

    print("=" * 60)
    print("CODEGUARD AI - NFR PERFORMANCE BENCHMARK")
    print("=" * 60)

    print(f"Sample lines: {len(code.splitlines())}")
    print(f"Runs: {RUNS}")
    print(f"Selected provider: {SELECTED_PROVIDER}")
    print(f"AI provider key configured: {ai_configured}")
    print(f"Performance target: Under {TARGET_SECONDS} seconds")
    print("\nStarting benchmark...\n")

    for run_number in range(1, RUNS + 1):

        # -----------------------------------------
        # 1. Measure static analysis
        # -----------------------------------------

        start = time.perf_counter()

        static_result = analyze_code(
            language="python",
            code=code,
            team_standards=[],
        )

        static_seconds = time.perf_counter() - start

        # -----------------------------------------
        # 2. Measure AI review
        # -----------------------------------------

        start = time.perf_counter()

        ai_result = run_ai_review(
            code=code,
            language="python",
            project_name="NFR-300-Line-Performance-Benchmark",
            static_issues=static_result.get("issues", []),
            team_standards=[],
            memory_experiences=[],
        )

        ai_seconds = time.perf_counter() - start

        # -----------------------------------------
        # 3. Calculate combined time
        # -----------------------------------------

        combined_seconds = static_seconds + ai_seconds

        static_times.append(static_seconds)
        ai_times.append(ai_seconds)
        combined_times.append(combined_seconds)

        ai_available = ai_result.get("ai_available")

        ai_availability.append(ai_available)

        run_data = {
            "run": run_number,
            "static_seconds": round(static_seconds, 3),
            "ai_seconds": round(ai_seconds, 3),
            "combined_seconds": round(combined_seconds, 3),
            "static_issue_count": len(
                static_result.get("issues", [])
            ),
            "ai_issue_count": len(
                ai_result.get("issues", [])
            ),
            "ai_available": ai_available,
        }

        run_results.append(run_data)

        print(
            f"Run {run_number}: "
            f"static={static_seconds:.3f}s, "
            f"AI={ai_seconds:.3f}s, "
            f"combined={combined_seconds:.3f}s, "
            f"AI available={ai_available}"
        )

    # -----------------------------------------
    # 4. Evaluate AI availability
    # -----------------------------------------

    ai_success_count = sum(
        value is True for value in ai_availability
    )

    if ai_success_count == RUNS:
        ai_status = "available_all_runs"

    elif ai_success_count > 0:
        ai_status = "available_some_runs"

    else:
        ai_status = "not_confirmed"

    # -----------------------------------------
    # 5. Calculate performance metrics
    # -----------------------------------------

    static_average = average(static_times)
    static_maximum = maximum(static_times)

    ai_average = average(ai_times)
    ai_maximum = maximum(ai_times)

    combined_average = average(combined_times)
    combined_maximum = maximum(combined_times)

    # A complete AI-assisted performance pass requires
    # successful AI reviews in every benchmark run.

    ai_all_runs_successful = ai_success_count == RUNS

    combined_average_meets_target = (
        ai_all_runs_successful
        and combined_average is not None
        and combined_average < TARGET_SECONDS
    )

    combined_maximum_meets_target = (
        ai_all_runs_successful
        and combined_maximum is not None
        and combined_maximum < TARGET_SECONDS
    )

    overall_performance_passed = (
        combined_average_meets_target
        and combined_maximum_meets_target
    )

    # -----------------------------------------
    # 6. Create benchmark report
    # -----------------------------------------

    report = {
        "benchmark": "CodeGuard AI 300-line performance",

        "created_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "git_revision": git_revision(),

        "python_version": platform.python_version(),

        "sample_language": "python",

        "sample_lines": len(code.splitlines()),

        "sample_characters": len(code),

        "runs": RUNS,

        "selected_provider": SELECTED_PROVIDER,

        "ai_provider_key_configured": ai_configured,

        "ai_status": ai_status,

        "ai_successful_runs": ai_success_count,

        "ai_all_runs_successful": ai_all_runs_successful,

        "summary_seconds": {
            "static_average": static_average,
            "static_maximum": static_maximum,
            "ai_average": ai_average,
            "ai_maximum": ai_maximum,
            "combined_average": combined_average,
            "combined_maximum": combined_maximum,
        },

        "target_seconds": TARGET_SECONDS,

        "static_average_meets_target": (
            static_average is not None
            and static_average < TARGET_SECONDS
        ),

        "combined_average_meets_target": (
            combined_average_meets_target
        ),

        "combined_maximum_meets_target": (
            combined_maximum_meets_target
        ),

        "overall_performance_passed": (
            overall_performance_passed
        ),

        "individual_runs": run_results,

        "limitations": [
            "Measures static analysis and AI review services directly.",
            "Does not include HTTP, authentication, Firebase persistence, or memory retrieval.",
            "AI timing includes provider latency and any provider fallback.",
            "This is a Python sample benchmark, not a measurement of every possible PR.",
            "Combined performance passes only when all AI review runs succeed.",
        ],
    }

    # -----------------------------------------
    # 7. Save a separate timestamped report
    # -----------------------------------------

    reports_dir = BACKEND_DIR / "reports"

    reports_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%dT%H%M%SZ")

    output_path = (
        reports_dir
        / f"nfr-performance-300-lines-{timestamp}.json"
    )

    output_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    # -----------------------------------------
    # 8. Display final results
    # -----------------------------------------

    print("\n" + "=" * 60)
    print("BENCHMARK SUMMARY")
    print("=" * 60)

    print(json.dumps(
        report["summary_seconds"],
        indent=2,
    ))

    print(f"\nAI status: {ai_status}")

    print(
        f"AI successful runs: "
        f"{ai_success_count}/{RUNS}"
    )

    print(
        f"Static average meets target: "
        f"{report['static_average_meets_target']}"
    )

    print(
        f"Combined average meets target: "
        f"{combined_average_meets_target}"
    )

    print(
        f"Combined maximum meets target: "
        f"{combined_maximum_meets_target}"
    )

    print(
        f"\nOVERALL PERFORMANCE: "
        f"{'PASSED' if overall_performance_passed else 'NOT VERIFIED'}"
    )

    print(f"\nReport saved: {output_path}")

    print("=" * 60)


if __name__ == "__main__":
    main()
