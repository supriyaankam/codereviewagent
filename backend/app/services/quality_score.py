"""Deterministic code quality scoring based on review findings and Python metrics."""

from __future__ import annotations

import ast
import hashlib
import re
from collections import defaultdict
from typing import Any, Iterable

from app.analyzers.finding_identity import (
    FindingIdentity,
    finding_identity,
    findings_equivalent,
)


_SEVERITY_PENALTIES = {
    "critical": 20,
    "error": 12,
    "warning": 5,
    "info": 1,
}
_CATEGORY_ALIASES = {
    "security": "security",
    "syntax": "correctness",
    "bug": "correctness",
    "correctness": "correctness",
    "quality": "maintainability",
    "complexity": "maintainability",
    "naming": "maintainability",
    "unused": "maintainability",
    "style": "style",
}
_LANGUAGE_LABELS = {
    "py": "Python",
    "python": "Python",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "java": "Java",
    "c": "C",
    "cpp": "C++",
    "c++": "C++",
    "csharp": "C#",
    "c#": "C#",
    "go": "Go",
    "ruby": "Ruby",
    "php": "PHP",
    "rust": "Rust",
    "kotlin": "Kotlin",
    "swift": "Swift",
}

def _normalized_title(issue: dict[str, Any]) -> str:
    title = re.sub(r"^\[[^\]]+\]\s*", "", str(issue.get("title", "")))
    return " ".join(re.findall(r"[a-z0-9]+", title.lower()))


def _line_number(issue: dict[str, Any]) -> int | None:
    try:
        return int(issue.get("line", issue.get("line_number", 0)) or 0)
    except (TypeError, ValueError):
        return None


def _finding_key(issue: dict[str, Any]) -> FindingIdentity | None:
    return finding_identity(issue)


def _same_finding(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Match cross-source duplicates using category, location, and title evidence."""
    return findings_equivalent(left, right)


def _eligible_ai_findings(
    issues: list[dict[str, Any]],
    ai_review_validated: bool,
    code: str,
) -> list[dict[str, Any]]:
    if not ai_review_validated:
        return []
    source_lines = code.splitlines()
    return [
        issue for issue in issues
        if isinstance(issue, dict)
        and str(issue.get("source", "")).strip().lower() == "ai"
        and str(issue.get("confidence", "")).strip().lower() == "high"
        and str(issue.get("severity", "")).strip().lower() in _SEVERITY_PENALTIES
        and str(issue.get("category", "")).strip().lower() in _CATEGORY_ALIASES
        and bool(_normalized_title(issue))
        and _line_number(issue) is not None
        and 0 <= (_line_number(issue) or 0) <= len(source_lines)
        and not (
            (_line_number(issue) or 0) > 0
            and not source_lines[(_line_number(issue) or 0) - 1].strip()
        )
    ]


def _unique_findings(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[FindingIdentity, dict[str, Any]] = {}
    unidentifiable: list[dict[str, Any]] = []
    severity_rank = {"critical": 0, "error": 1, "warning": 2, "info": 3}

    for issue in issues:
        if not isinstance(issue, dict):
            continue
        key = _finding_key(issue)
        if key is None:
            unidentifiable.append(issue)
            continue
        current = unique.get(key)
        if current is None:
            unique[key] = issue
        elif (
            severity_rank.get(str(issue.get("severity", "info")).lower(), 3),
            str(issue.get("category", "")).lower(),
            str(issue.get("source", "")).lower(),
            str(issue.get("title", "")).strip().lower(),
        ) < (
            severity_rank.get(str(current.get("severity", "info")).lower(), 3),
            str(current.get("category", "")).lower(),
            str(current.get("source", "")).lower(),
            str(current.get("title", "")).strip().lower(),
        ):
            unique[key] = issue
    return [unique[key] for key in sorted(unique)] + unidentifiable


class _ComplexityVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.complexities: list[int] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.complexities.append(_cyclomatic_complexity(node))
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef


def _cyclomatic_complexity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    decisions = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.IfExp,
        ast.ExceptHandler,
        ast.comprehension,
        ast.Match,
    )
    count = 1 + sum(isinstance(child, decisions) for child in ast.walk(node))
    count += sum(
        max(0, len(child.values) - 1)
        for child in ast.walk(node)
        if isinstance(child, ast.BoolOp)
    )
    return count


def _complexity_description(language: str, measurable: bool) -> str:
    normalized_language = language.strip().lower()
    display_language = _LANGUAGE_LABELS.get(
        normalized_language,
        normalized_language.title() or "selected language",
    )
    if normalized_language in {"python", "py"}:
        return (
            "Cyclomatic complexity is measured from the Python AST."
            if measurable
            else "Cyclomatic complexity could not be measured because the Python source has invalid syntax."
        )
    return f"Cyclomatic complexity is not measured for {display_language} reviews."


def _python_metrics(code: str, language: str) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        "nonblank_lines": sum(bool(line.strip()) for line in code.splitlines()),
        "functions_measured": None,
        "max_cyclomatic_complexity": None,
        "complexity_measurable": False,
        "complexity_description": _complexity_description(language, False),
    }
    if language.strip().lower() not in {"python", "py"}:
        return metrics

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return metrics

    visitor = _ComplexityVisitor()
    visitor.visit(tree)
    metrics.update(
        functions_measured=len(visitor.complexities),
        max_cyclomatic_complexity=max(visitor.complexities, default=1),
        complexity_measurable=True,
        complexity_description=_complexity_description(language, True),
    )
    return metrics


def calculate_quality_score(
    code: str,
    language: str,
    ai_issues: list[dict[str, Any]],
    static_issues: list[dict[str, Any]],
    *,
    ai_review_validated: bool = False,
) -> dict[str, Any]:
    """Return a reproducible 0-100 score, category scores, factors, and metrics.

    Unique static findings and accepted, grounded, high-confidence AI findings
    affect finding penalties. Python complexity is computed directly from source.
    """
    metrics = _python_metrics(code, language)
    unique_static = _unique_findings(static_issues)
    accepted_ai = _eligible_ai_findings(ai_issues, ai_review_validated, code)
    accepted_ai.sort(key=lambda issue: (
        _line_number(issue) or 0,
        str(issue.get("file_path", issue.get("path", ""))),
        str(issue.get("category", "")).lower(),
        _normalized_title(issue),
        str(issue.get("explanation", "")).lower(),
    ))
    unique_ai: list[dict[str, Any]] = []
    for issue in accepted_ai:
        if any(_same_finding(issue, static) for static in unique_static):
            continue
        if any(_same_finding(issue, prior) for prior in unique_ai):
            continue
        unique_ai.append(issue)
    findings = [*unique_static, *unique_ai]
    category_penalties: defaultdict[str, int] = defaultdict(int)
    factors: list[str] = []
    max_complexity = metrics["max_cyclomatic_complexity"]

    for issue in findings:
        severity = str(issue.get("severity", "info")).lower()
        penalty = _SEVERITY_PENALTIES.get(severity, 0)
        category = _CATEGORY_ALIASES.get(str(issue.get("category", "")).lower(), "maintainability")
        if (
            category == "maintainability"
            and str(issue.get("category", "")).lower() == "complexity"
            and max_complexity is not None
            and max_complexity > 10
        ):
            continue
        category_penalties[category] += penalty
        if penalty:
            source_label = "AI finding" if str(issue.get("source", "")).lower() == "ai" else "Static finding"
            factors.append(
                f"{source_label}: {issue.get('title', 'Finding')}: -{penalty} points ({severity})."
            )

    complexity_penalty = 0
    if max_complexity is not None and max_complexity > 10:
        complexity_penalty = min(30, (max_complexity - 10) * 2)
        category_penalties["maintainability"] += complexity_penalty
        factors.append(
            f"Maximum measured function complexity is {max_complexity} "
            f"(threshold 10): -{complexity_penalty} points."
        )

    category_scores = {
        name: max(0, 100 - min(100, category_penalties[name]))
        for name in ("correctness", "security", "maintainability", "style")
    }
    score = max(0, 100 - sum(category_penalties.values()))

    if not factors:
        factors.append("No confirmed findings reduced the score.")
    if not metrics["complexity_measurable"]:
        factors.append(metrics["complexity_description"])

    return {
        "score": score,
        "categories": category_scores,
        "factors": factors,
        "metrics": metrics,
        "method": {
            "finding_penalties": _SEVERITY_PENALTIES,
            "complexity_threshold": 10,
            "complexity_points_per_step": 2,
            "complexity_penalty_cap": 30,
            "notes": (
                "Finding penalties use unique static findings and accepted, grounded AI findings "
                "marked high confidence. Medium- and low-confidence AI findings and AI results "
                "from failed or rejected reviews are excluded. Static findings take precedence "
                "over matching AI findings. Duplicate detection uses source line and issue-title "
                "identity; distinct titles on the same line remain separate. These safeguards do "
                "not prove an AI finding is correct. The overall score subtracts all eligible "
                "penalties and floors at zero; each category score independently subtracts only "
                "penalties assigned to that category and is also floored at zero. Category scores "
                "are not averaged to calculate the overall score. Penalties are critical "
                "20, error 12, warning 5, and info 1 points, plus a complexity penalty of 2 points "
                "per level above 10, capped at 30 when a complexity metric is available."
            ),
        },
    }


def calculate_project_quality_score(files: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-file scores without collapsing findings from different files."""
    file_scores = []
    category_penalties: defaultdict[str, int] = defaultdict(int)
    factors: list[str] = []
    total_penalty = 0
    nonblank_lines = 0
    max_complexity: int | None = None
    functions_measured = 0
    complexity_measurable = False
    analyzed_files = 0
    languages: set[str] = set()
    unique_sources: dict[tuple[str, str], str] = {}

    for file in files:
        analyzed_files += 1
        result = calculate_quality_score(
            code=file["code"],
            language=file["language"],
            ai_issues=file.get("ai_issues", []),
            static_issues=file.get("static_issues", []),
            ai_review_validated=file.get("ai_available", False),
        )
        path = str(file["path"])
        language = str(file["language"])
        languages.add(language)
        source_digest = hashlib.sha256(file["code"].encode("utf-8")).hexdigest()
        source_key = (language.strip().lower(), source_digest)
        duplicate_of = unique_sources.get(source_key)
        if duplicate_of is None:
            unique_sources[source_key] = path
        file_score = {
            "path": path,
            "language": language,
            "score": result["score"],
        }
        if duplicate_of is not None:
            file_score["duplicate_of"] = duplicate_of
        file_scores.append(file_score)
        metrics = result["metrics"]
        nonblank_lines += metrics["nonblank_lines"]
        if metrics["complexity_measurable"]:
            complexity_measurable = True
            functions_measured += metrics["functions_measured"] or 0
            measured = metrics["max_cyclomatic_complexity"]
            max_complexity = max(max_complexity or 0, measured or 0)
        if duplicate_of is not None:
            continue
        total_penalty += 100 - result["score"]
        for category, category_score in result["categories"].items():
            category_penalties[category] += 100 - category_score
        factors.extend(f"{path}: {factor}" for factor in result["factors"])

    categories = {
        name: max(0, 100 - min(100, category_penalties[name]))
        for name in ("correctness", "security", "maintainability", "style")
    }
    complexity_description = " ".join(
        _complexity_description(
            language,
            complexity_measurable and language.strip().lower() in {"python", "py"},
        )
        for language in sorted(languages, key=str.lower)
    )
    if not factors:
        factors.append("No confirmed findings reduced the score.")

    return {
        "score": max(0, 100 - min(100, total_penalty)),
        "categories": categories,
        "factors": factors,
        "metrics": {
            "analyzed_files": analyzed_files,
            "nonblank_lines": nonblank_lines,
            "functions_measured": functions_measured if complexity_measurable else None,
            "max_cyclomatic_complexity": max_complexity,
            "complexity_measurable": complexity_measurable,
            "complexity_description": complexity_description,
        },
        "files": file_scores,
        "method": {
            "finding_penalties": _SEVERITY_PENALTIES,
            "complexity_threshold": 10,
            "complexity_points_per_step": 2,
            "complexity_penalty_cap_per_file": 30,
            "notes": (
                "The project score starts at 100 and subtracts each file's unique static findings "
                "and accepted, grounded, high-confidence AI findings, plus available complexity "
                "penalties. Medium- and low-confidence AI findings and AI results "
                "from failed or rejected reviews are excluded. Static findings take precedence "
                "over matching AI findings. Identical source files in the same language contribute "
                "only once to the project total. AI confidence and grounding do not prove a finding "
                "is correct."
            ),
        },
    }
