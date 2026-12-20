
import json
import logging
import re
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_role

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])

BACKEND_DIR = Path(__file__).resolve().parents[2]
EVALUATION_SCRIPT = BACKEND_DIR / "static_evaluation.py"
R2_REPORT_PATH = BACKEND_DIR / "reports" / "r2-benchmark.json"


@router.post("/run")
def run_evaluation(
    _: str = Depends(require_role("reviewer", "admin"))
):
    """Run the controlled CodeGuard benchmark and return measured results."""

    if not EVALUATION_SCRIPT.is_file():
        raise HTTPException(
            status_code=500,
            detail="Evaluation script was not found."
        )

    try:
        result = subprocess.run(
            [sys.executable, str(EVALUATION_SCRIPT)],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )

        if result.returncode != 0:
            logger.error(
                "[evaluation] script failed: %s",
                result.stderr[-2000:]
            )
            raise HTTPException(
                status_code=500,
                detail="Benchmark evaluation failed."
            )

        report = result.stdout

        def get_number(label):
            match = re.search(
                rf"^{re.escape(label)}:\s*(\d+(?:\.\d+)?)",
                report,
                re.MULTILINE
            )
            return float(match.group(1)) if match else None

        metrics = {
            "total_test_cases": get_number("Total test cases"),
            "tp": get_number("TP"),
            "fp": get_number("FP"),
            "fn": get_number("FN"),
            "tn": get_number("Clean True-Negative Samples"),
            "other_findings": get_number("Unclassified / Other Findings"),
            "precision": get_number("Precision"),
            "recall": get_number("Recall"),
            "f1_score": get_number("F1 Score"),
        }

        if any(value is None for value in metrics.values()):
            raise HTTPException(
                status_code=500,
                detail="Could not extract all evaluation metrics."
            )

        return {
            "status": "success",
            "evaluation_type": "controlled_benchmark",
            "metrics": metrics,
            "report": report,
        }

    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=504,
            detail="Evaluation exceeded the time limit."
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("[evaluation] unexpected failure")
        raise HTTPException(
            status_code=500,
            detail="Could not complete benchmark evaluation."
        ) from exc


@router.get("/r2-report")
def get_r2_report(
    _: str = Depends(require_role("reviewer", "admin"))
):
    if not R2_REPORT_PATH.is_file():
        raise HTTPException(
            status_code=404,
            detail="R2 report not found."
        )

    try:
        return json.loads(
            R2_REPORT_PATH.read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        logger.exception("[evaluation] could not read R2 report")
        raise HTTPException(
            status_code=500,
            detail="Could not read R2 report."
        ) from exc
