"""
Code analyzer orchestrator.

Runs all analysis passes in sequence and returns a unified, de-duplicated
result set.  Submitted code is NEVER executed.
"""

from __future__ import annotations

import logging

from app.analyzers.base import Issue, Severity, Category
from app.analyzers.finding_identity import (
    FindingIdentity,
    finding_identity,
    findings_equivalent,
)
from app.analyzers.language_analyzer import (
    canonical_language,
    check_language_syntax,
    parser_cache_scope,
)
from app.analyzers.python_analyzer import (
    check_syntax,
    run_ast_analysis,
    run_pylint_analysis,
)
from app.analyzers.javascript_analyzer import analyze_javascript
from app.analyzers.cpp_analyzer import analyze_cpp
from app.analyzers.tree_sitter_semantic_analyzer import analyze_tree_sitter_semantics
from app.analyzers.tree_sitter_value_tracker import analyze_tree_sitter_value_tracking
from app.analyzers.security_analyzer import (
    run_bandit_analysis,
    run_secret_detection,
)
from app.services.team_standard_analyzer import analyze_team_standards

logger = logging.getLogger(__name__)

# ── Severity ordering for sorting ────────────────────────────────────────────

_SEVERITY_ORDER: dict[str, int] = {
    Severity.critical: 0,
    Severity.error:    1,
    Severity.warning:  2,
    Severity.info:     3,
}


def _build_summary(issues: list[Issue]) -> dict:
    summary: dict[str, int] = {
        "total":    len(issues),
        "critical": 0,
        "error":    0,
        "warning":  0,
        "info":     0,
    }
    by_category: dict[str, int] = {}
    by_source:   dict[str, int] = {}

    for issue in issues:
        summary[issue.severity.value] = summary.get(issue.severity.value, 0) + 1
        by_category[issue.category.value] = by_category.get(issue.category.value, 0) + 1
        by_source[issue.source]           = by_source.get(issue.source, 0) + 1

    return {"counts": summary, "by_category": by_category, "by_source": by_source}


def _deduplicate(issues: list[Issue]) -> list[Issue]:
    """
    Merge exact and equivalent findings across analyzers.
    Preserve the highest severity and all detection sources.
    """
    merged: list[Issue] = []

    for issue in issues:
        sources = set(issue.detection_sources or [issue.source])
        match_index = None

        current_key = finding_identity(issue)

        for index, existing in enumerate(merged):
            existing_key = finding_identity(existing)

            exact_match = (
                current_key is not None
                and current_key == existing_key
            )

            equivalent_match = findings_equivalent(existing, issue)

            if exact_match or equivalent_match:
                match_index = index
                break

        if match_index is None:
            issue.detection_sources = sorted(sources)
            merged.append(issue)
            continue

        existing = merged[match_index]
        all_sources = set(
            existing.detection_sources or [existing.source]
        )
        all_sources.update(sources)

        if (
            _SEVERITY_ORDER.get(issue.severity, 99)
            < _SEVERITY_ORDER.get(existing.severity, 99)
        ):
            issue.detection_sources = sorted(all_sources)
            merged[match_index] = issue
        else:
            existing.detection_sources = sorted(all_sources)

    return merged

def _prefer_team_standard_findings(issues: list[Issue]) -> list[Issue]:
    team_lines = {
        issue.line for issue in issues if issue.team_standard
    }
    if not team_lines:
        return issues
    return [
        issue for issue in issues
        if not (
            not issue.team_standard
            and issue.line in team_lines
            and any(
                word in (issue.title + " " + issue.description).lower()
                for word in (
                    "password", "api key", "secret", "token", "credential",
                    "database connection", "connection string",
                )
            )
        )
    ]


def _team_standard_issues(language: str, code: str, standards: list[dict]) -> list[Issue]:
    return [
        Issue(
            category=Category.security if raw["category"] == "security" else Category.quality,
            severity=Severity(raw["severity"]),
            title=raw["title"],
            description=raw["description"],
            recommendation=raw["recommendation"],
            line=raw["line"],
            source="team_standard",
            column=raw["column"],
            team_standard=True,
            standard_id=raw["standard_id"],
            standard_name=raw["standard_name"],
        )
        for raw in analyze_team_standards(language, code, standards)
    ]


def analyze_code(language: str, code: str, team_standards: list[dict] | None = None) -> dict:
    """Analyze source while reusing parser output only for this analysis call."""
    with parser_cache_scope():
        return _analyze_code(language, code, team_standards)


def _analyze_code(language: str, code: str, team_standards: list[dict] | None = None) -> dict:
    """
    Run all applicable analysis passes for the given language.
    Code is NEVER executed — only parsed and inspected statically.

    Returns:
        {
            "language":  str,
            "supported": bool,
            "has_syntax_error": bool,
            "issues": [
                {
                    "category", "severity", "title", "description",
                    "recommendation", "line", "column", "source"
                }
            ],
            "summary": {
                "counts":      {total, critical, error, warning, info},
                "by_category": {...},
                "by_source":   {...},
            }
        }
    """
    requested_language = language.strip().lower()
    lang = canonical_language(requested_language) or requested_language

    logger.info("[analyzer] language=%s  code_length=%d chars", lang, len(code))

    if lang != "python":
        syntax_issues = check_language_syntax(lang, code)
        secret_issues = run_secret_detection(code, lang)
        semantic_issues = (
            analyze_tree_sitter_semantics(lang, code)
            if syntax_issues == []
            else []
        )
        value_tracking_issues = (
            analyze_tree_sitter_value_tracking(
                lang,
                code,
                include_unused_assignments=True,
            )
            if syntax_issues == []
            else []
        )
        javascript_issues = (
            analyze_javascript(code)
            if lang in {"javascript", "js"} and not syntax_issues
            else []
        )
        cpp_issues = (
            analyze_cpp(code)
            if lang in {"cpp", "c++"} and not syntax_issues
            else []
        )
        standard_issues = _team_standard_issues(lang, code, team_standards or [])
        issues = [
            *(syntax_issues or []),
            *secret_issues,
            *semantic_issues,
            *value_tracking_issues,
            *javascript_issues,
            *cpp_issues,
            *standard_issues,
        ]
        issues = _deduplicate(issues)
        issues = _prefer_team_standard_findings(issues)
        issues.sort(key=lambda issue: (_SEVERITY_ORDER.get(issue.severity, 99), issue.line))
        supported = syntax_issues is not None
        is_javascript = lang in {"javascript", "js"}
        is_cpp = lang in {"cpp", "c++"}
        message = (
            (
                "Parser-backed syntax validation and conservative JavaScript semantic checks, "
                "literal credential checks, and enabled team standards are available; general "
                "vulnerability and lint analysis are not configured."
                if is_javascript else
                "Parser-backed syntax validation, conservative C++ correctness and runtime checks, "
                "literal credential checks, and enabled team standards are available for C++; "
                "broader vulnerability and lint analysis are not configured."
                if is_cpp else
                f"Parser-backed syntax validation, conservative division/remainder-by-zero checks, "
                f"literal credential checks, and enabled team standards are available for {language}; "
                "broader semantic, vulnerability, and lint analysis are not configured."
            )
            if supported else
            f"No static parser is configured for {language}; enabled team standards were checked."
        )
        logger.info(
            "[analyzer] language=%s parser_syntax=%s findings=%d",
            lang,
            supported,
            len(issues),
        )
        return {
            "language":        lang,
            "issues":          [issue.to_dict() for issue in issues],
            "summary":         _build_summary(issues),
            "supported":       supported,
            "has_syntax_error": any(issue.category == Category.syntax for issue in syntax_issues or []),
            "message":         message,
            "capabilities":    (
                ["syntax", "semantic", "secrets", "team_standards"]
                if supported else ["team_standards"]
            ),
        }

    issues: list[Issue] = []
    ast_issues: list[Issue] = []

    # ── Pass 1: syntax check ──────────────────────────────────────────────
    logger.info("[analyzer] pass=syntax  started")
    syntax_issues = check_syntax(code)
    has_syntax_error = len(syntax_issues) > 0
    issues.extend(syntax_issues)
    logger.info("[analyzer] pass=syntax  issues=%d  has_error=%s", len(syntax_issues), has_syntax_error)

    if not has_syntax_error:
        # ── Pass 2: AST structural analysis ──────────────────────────────
        logger.info("[analyzer] pass=ast  started")
        ast_issues = run_ast_analysis(code)
        issues.extend(ast_issues)
        logger.info("[analyzer] pass=ast  issues=%d", len(ast_issues))

        # ── Pass 3: Pylint quality + naming + unused ──────────────────────
        logger.info("[analyzer] pass=pylint  started")
        pylint_issues = run_pylint_analysis(code)
        issues.extend(pylint_issues)
        logger.info("[analyzer] pass=pylint  issues=%d", len(pylint_issues))

        # ── Pass 4: shared Tree-sitter semantic checks ───────────────────
        semantic_issues = analyze_tree_sitter_semantics("python", code)
        issues.extend(semantic_issues)
        logger.info("[analyzer] pass=tree_sitter_semantic  issues=%d", len(semantic_issues))
        value_tracking_issues = analyze_tree_sitter_value_tracking("python", code)
        issues.extend(value_tracking_issues)
        logger.info(
            "[analyzer] pass=tree_sitter_value_tracking  issues=%d",
            len(value_tracking_issues),
        )
    else:
        logger.info("[analyzer] skipping AST + Pylint passes due to syntax error")

    # ── Pass 4: Bandit security (runs even with syntax errors) ───────────
    logger.info("[analyzer] pass=bandit  started")
    bandit_issues = run_bandit_analysis(code)
    if not has_syntax_error:
        builtin_ast_findings = {
            (issue.title, issue.line)
            for issue in ast_issues
            if issue.title in {"Use of eval()", "Use of exec()"}
        }
        bandit_issues = [
            issue for issue in bandit_issues
            if not (
                issue.title.startswith("[B307]")
                and ("Use of eval()", issue.line) not in builtin_ast_findings
            )
            and not (
                issue.title.startswith("[B102]")
                and ("Use of exec()", issue.line) not in builtin_ast_findings
            )
        ]
    issues.extend(bandit_issues)
    logger.info("[analyzer] pass=bandit  issues=%d", len(bandit_issues))

    # ── Pass 5: syntax-aware secret detection ────────────────────────────
    logger.info("[analyzer] pass=secrets  started")
    secret_issues = run_secret_detection(code)
    issues.extend(secret_issues)
    logger.info("[analyzer] pass=secrets  issues=%d", len(secret_issues))

    # ── Post-process ──────────────────────────────────────────────────────
    if team_standards:
        issues.extend(_team_standard_issues(lang, code, team_standards))

    issues = _deduplicate(issues)

    # Prefer the named team-standard finding over a generic secret/analyzer
    # finding on the same source line.
    issues = _prefer_team_standard_findings(issues)
    issues.sort(key=lambda i: (_SEVERITY_ORDER.get(i.severity, 99), i.line))

    logger.info("[analyzer] TOTAL issues after dedup+sort: %d", len(issues))

    return {
        "language":        "python",
        "issues":          [i.to_dict() for i in issues],
        "summary":         _build_summary(issues),
        "supported":       True,
        "has_syntax_error": has_syntax_error,
        "capabilities":    [
            "syntax", "semantic", "ast", "pylint", "bandit", "secrets", "team_standards",
        ],
    }
