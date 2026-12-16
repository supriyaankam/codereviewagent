import unittest

from app.analyzers.base import Category, Issue, Severity
from app.analyzers.finding_identity import finding_identity, findings_equivalent
from app.services.code_analyzer import _deduplicate
from app.services.quality_score import calculate_quality_score


class FindingIdentityTests(unittest.TestCase):
    def test_exact_identity_uses_path_category_title_and_full_available_location(self):
        first = {
            "path": r"src\logic.cpp",
            "category": "correctness",
            "title": "[R-17] Invalid array index",
            "line": 8,
            "column": 12,
            "source": "tree_sitter",
        }
        same = {
            **first,
            "path": "src/logic.cpp",
            "title": "Invalid array index",
            "source": "cpp_analyzer",
        }

        self.assertEqual(finding_identity(first), finding_identity(same))
        self.assertNotEqual(
            finding_identity(first),
            finding_identity({**same, "column": 24}),
        )
        self.assertNotEqual(
            finding_identity(first),
            finding_identity({**same, "category": "quality"}),
        )
        self.assertNotEqual(
            finding_identity(first),
            finding_identity({**same, "path": "src/other.cpp"}),
        )

    def test_same_line_findings_need_category_and_title_evidence_to_match(self):
        division = {
            "title": "Possible division by zero",
            "category": "quality",
            "line": 4,
            "column": 8,
        }
        paraphrased_division = {
            "title": "Division by zero when the divisor is empty",
            "category": "correctness",
            "line": 4,
            "source": "ai",
        }
        null_dereference = {
            "title": "Null reference dereference",
            "category": "correctness",
            "line": 4,
        }

        self.assertTrue(findings_equivalent(division, paraphrased_division))
        self.assertFalse(findings_equivalent(division, null_dereference))
        self.assertFalse(findings_equivalent(
            {**division, "category": "security"},
            {**division, "category": "quality"},
        ))
        self.assertFalse(findings_equivalent(
            division,
            {**paraphrased_division, "column": 21},
        ))
        self.assertFalse(findings_equivalent(
            {**division, "file_path": "one/file.cpp"},
            {**paraphrased_division, "file_path": "two/file.cpp"},
        ))

    def test_issue_kind_matches_different_titles_but_not_different_expressions(self):
        static_division = {
            "title": "Potential division by empty container size",
            "description": "Division by 'items.size()' may fail when 'items' is empty.",
            "category": "correctness",
            "line": 4,
            "column": 12,
        }
        ai_division = {
            "title": "Zero divisor when `items.size()` is zero",
            "explanation": "The expression `items.size()` can evaluate to zero.",
            "category": "quality",
            "line": 4,
            "source": "ai",
        }
        other_expression = {
            **ai_division,
            "title": "Division by zero when `scores.size()` is zero",
            "explanation": "The expression `scores.size()` can evaluate to zero.",
        }

        self.assertTrue(findings_equivalent(static_division, ai_division))
        self.assertFalse(findings_equivalent(static_division, other_expression))

    def test_distinct_issue_kinds_on_the_same_line_are_not_equivalent(self):
        division = {
            "title": "Possible division by zero",
            "category": "correctness",
            "line": 4,
        }
        null_dereference = {
            "title": "Null reference access",
            "category": "correctness",
            "line": 4,
        }

        self.assertFalse(findings_equivalent(division, null_dereference))

    def test_static_dedup_preserves_distinct_same_line_locations_and_categories(self):
        def issue(category, column, severity, source):
            return Issue(
                category=category,
                severity=severity,
                title="Invalid array index",
                description="The index is outside the valid range.",
                recommendation="Use an index within the collection bounds.",
                line=3,
                column=column,
                source=source,
            )

        issues = _deduplicate([
            issue(Category.correctness, 7, Severity.warning, "tree_sitter"),
            issue(Category.correctness, 19, Severity.warning, "cpp_analyzer"),
            issue(Category.correctness, 7, Severity.error, "cpp_analyzer"),
            issue(Category.quality, 7, Severity.warning, "team_standard"),
        ])

        self.assertEqual(len(issues), 3)
        self.assertEqual(
            sorted((item.category.value, item.column, item.severity.value) for item in issues),
            [
                ("correctness", 7, "error"),
                ("correctness", 19, "warning"),
                ("quality", 7, "warning"),
            ],
        )

    def test_line_only_findings_require_distinct_semantic_evidence(self):
        first = {
            "title": "Potential runtime error",
            "category": "correctness",
            "line": 6,
            "description": "The divisor can be zero.",
            "recommendation": "Check the divisor before use.",
        }
        second = {
            **first,
            "description": "The reference can be null.",
            "recommendation": "Check the reference before use.",
        }

        self.assertNotEqual(finding_identity(first), finding_identity(second))
        self.assertIsNone(finding_identity({
            "title": "Potential runtime error",
            "category": "correctness",
            "line": 6,
        }))

        issues = _deduplicate([
            Issue(
                category=Category.correctness,
                severity=Severity.warning,
                title=first["title"],
                description=first["description"],
                recommendation=first["recommendation"],
                line=first["line"],
            ),
            Issue(
                category=Category.correctness,
                severity=Severity.warning,
                title=second["title"],
                description=second["description"],
                recommendation=second["recommendation"],
                line=second["line"],
            ),
        ])
        self.assertEqual(len(issues), 2)

    def test_score_matches_static_and_ai_duplicates_without_merging_distinct_same_line_bugs(self):
        source = "ratio = numerator / denominator; account.name = null;\n"
        static_issue = {
            "title": "Possible division by zero",
            "line": 1,
            "column": 9,
            "severity": "warning",
            "category": "quality",
            "source": "tree_sitter",
        }
        duplicate_ai_issue = {
            "title": "Division by zero if denominator is zero",
            "line": 1,
            "severity": "critical",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }
        distinct_ai_issue = {
            "title": "Null reference access on account",
            "line": 1,
            "column": 35,
            "severity": "error",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }

        result = calculate_quality_score(
            source,
            "javascript",
            [duplicate_ai_issue, distinct_ai_issue],
            [static_issue],
            ai_review_validated=True,
        )

        self.assertEqual(result["score"], 83)
        self.assertEqual(
            sum("points (" in factor for factor in result["factors"]),
            2,
        )


if __name__ == "__main__":
    unittest.main()
