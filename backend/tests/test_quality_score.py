import unittest

from app.services.quality_score import (
    calculate_project_quality_score,
    calculate_quality_score,
)
from app.services.code_analyzer import analyze_code


class QualityScoreTests(unittest.TestCase):
    def test_non_python_complexity_messages_name_the_selected_language(self):
        expected_labels = {
            "c": "C",
            "cpp": "C++",
            "java": "Java",
            "javascript": "JavaScript",
            "typescript": "TypeScript",
            "go": "Go",
        }
        for language, expected_label in expected_labels.items():
            with self.subTest(language=language):
                result = calculate_quality_score("int value = 1;\n", language, [], [])

                self.assertIn(expected_label,
                              result["metrics"]["complexity_description"])
                self.assertTrue(any(
                    result["metrics"]["complexity_description"] == factor
                    for factor in result["factors"]
                ))
                self.assertNotIn("Python", result["metrics"]["complexity_description"])
                self.assertNotIn("Python", result["method"]["notes"])

    def test_overall_score_uses_cumulative_penalties_while_categories_show_their_own(self):
        code = "\n".join(f"int value_{index} = {index};" for index in range(8))
        findings = [
            {
                "title": f"Critical issue {index}",
                "line": index + 1,
                "severity": "critical",
                "category": "security",
                "source": "tree_sitter",
            }
            for index in range(4)
        ] + [
            {
                "title": f"Correctness issue {index}",
                "line": index + 5,
                "severity": "critical",
                "category": "correctness",
                "source": "tree_sitter",
            }
            for index in range(2)
        ] + [
            {
                "title": "Maintainability issue",
                "line": 7,
                "severity": "error",
                "category": "quality",
                "source": "tree_sitter",
            },
            {
                "title": "Style issue",
                "line": 8,
                "severity": "info",
                "category": "style",
                "source": "tree_sitter",
            },
        ]

        result = calculate_quality_score(code, "c", [], findings)

        self.assertEqual(result["score"], 0)
        self.assertEqual(result["categories"], {
            "correctness": 60,
            "security": 20,
            "maintainability": 88,
            "style": 99,
        })
        self.assertIn("not averaged", result["method"]["notes"])

    def test_duplicate_c_static_and_ai_finding_uses_one_static_penalty(self):
        code = "int value = 1;\n"
        static_finding = {
            "title": "Unsafe integer value",
            "line": 1,
            "severity": "error",
            "category": "correctness",
            "source": "tree_sitter",
        }
        ai_finding = {
            **static_finding,
            "severity": "critical",
            "source": "ai",
            "confidence": "high",
        }

        result = calculate_quality_score(
            code, "c", [ai_finding], [static_finding], ai_review_validated=True
        )

        self.assertEqual(result["score"], 88)
        self.assertEqual(result["categories"]["correctness"], 88)
        self.assertEqual(
            len([factor for factor in result["factors"] if "points (" in factor]),
            1,
        )

    def test_cpp_container_division_ai_paraphrase_keeps_static_penalty(self):
        code = """#include <vector>
int f(const std::vector<int>& items) {
    return 42 / items.size();
}
"""
        static_issues = analyze_code("cpp", code)["issues"]
        static_finding = next(
            issue for issue in static_issues
            if issue["title"] == "Potential division by empty container size"
        )
        ai_finding = {
            "title": "Division by zero when `items.size()` is zero",
            "explanation": "The divisor `items.size()` may be zero.",
            "line": static_finding["line"],
            "severity": "critical",
            "category": "quality",
            "source": "ai",
            "confidence": "high",
        }

        result = calculate_quality_score(
            code,
            "cpp",
            [ai_finding],
            static_issues,
            ai_review_validated=True,
        )

        self.assertEqual(result["score"], 95)
        finding_factors = [factor for factor in result["factors"] if "points (" in factor]
        self.assertEqual(len(finding_factors), 1)
        self.assertIn("Static finding", finding_factors[0])

    def test_equivalent_issue_types_deduplicate_across_languages(self):
        examples = {
            "python": "value = numerator / denominator\n",
            "javascript": "const value = numerator / denominator;\n",
            "java": "class Demo { int value = numerator / denominator; }\n",
            "rust": "fn f() { let value = numerator / denominator; }\n",
        }
        for language, code in examples.items():
            with self.subTest(language=language):
                static_finding = {
                    "title": "Possible division by zero",
                    "line": 1,
                    "severity": "warning",
                    "category": "correctness",
                    "source": "static",
                }
                ai_finding = {
                    "title": "Zero divisor may cause a division failure",
                    "line": 1,
                    "severity": "critical",
                    "category": "quality",
                    "source": "ai",
                    "confidence": "high",
                }

                result = calculate_quality_score(
                    code,
                    language,
                    [ai_finding],
                    [static_finding],
                    ai_review_validated=True,
                )

                self.assertEqual(result["score"], 95)
                finding_factors = [
                    factor for factor in result["factors"] if "points (" in factor
                ]
                self.assertEqual(len(finding_factors), 1)
                self.assertIn("Static finding", finding_factors[0])

    def test_same_issue_on_different_lines_is_penalized_twice(self):
        static_finding = {
            "title": "Possible division by zero",
            "line": 1,
            "severity": "warning",
            "category": "correctness",
            "source": "static",
        }
        ai_finding = {
            "title": "Zero divisor may cause division failure",
            "line": 2,
            "severity": "error",
            "category": "quality",
            "source": "ai",
            "confidence": "high",
        }

        result = calculate_quality_score(
            "first = numerator / denominator\nsecond = a / b\n",
            "python",
            [ai_finding],
            [static_finding],
            ai_review_validated=True,
        )

        self.assertEqual(result["score"], 83)
        self.assertEqual(
            len([factor for factor in result["factors"] if "points (" in factor]),
            2,
        )

    def test_unmatched_validated_ai_finding_still_affects_score(self):
        ai_finding = {
            "title": "Null dereference of account",
            "line": 1,
            "severity": "error",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }

        result = calculate_quality_score(
            "account.name.upper()\n",
            "javascript",
            [ai_finding],
            [],
            ai_review_validated=True,
        )

        self.assertEqual(result["score"], 88)
        self.assertIn("AI finding", result["factors"][0])

    def test_clean_python_starts_at_one_hundred(self):
        result = calculate_quality_score("def add(a, b):\n    return a + b\n", "python", [], [])

        self.assertEqual(result["score"], 100)
        self.assertTrue(result["metrics"]["complexity_measurable"])
        self.assertEqual(result["metrics"]["max_cyclomatic_complexity"], 1)

    def test_duplicate_static_and_ai_finding_is_only_counted_once(self):
        finding = {
            "title": "Mutable default argument",
            "line": 2,
            "severity": "warning",
            "category": "quality",
            "source": "ast",
        }
        ai_finding = {**finding, "source": "ai", "confidence": "high"}
        result = calculate_quality_score(
            "def f(x=[]):\n    return x\n",
            "python",
            [ai_finding],
            [finding],
            ai_review_validated=True,
        )

        self.assertEqual(result["score"], 95)

    def test_validated_high_confidence_ai_findings_affect_score_deterministically(self):
        code = "def f(value=[]):\n    return value\n"
        static_finding = {
            "title": "Mutable default argument",
            "line": 1,
            "severity": "warning",
            "category": "quality",
            "source": "ast",
        }
        ai_finding = {
            "title": "Possible SQL injection",
            "line": 2,
            "severity": "critical",
            "category": "security",
            "source": "ai",
            "confidence": "high",
        }
        results = [
            calculate_quality_score(
                code,
                "python",
                [ai_finding],
                [static_finding],
                ai_review_validated=True,
            )
            for _ in range(2)
        ]
        self.assertEqual([result["score"] for result in results], [75, 75])
        self.assertEqual(results[0]["factors"], results[1]["factors"])
        self.assertIn("accepted, grounded AI findings", results[0]["method"]["notes"])

    def test_duplicate_static_findings_are_deduplicated_in_stable_order(self):
        first = {
            "title": "Mutable default argument",
            "line": 1,
            "column": 1,
            "severity": "warning",
            "category": "quality",
            "source": "ast",
        }
        duplicate = {
            **first,
            "title": "[Pylint] Mutable default argument",
            "severity": "error",
            "source": "pylint",
        }

        result = calculate_quality_score(
            "def f(value=[]):\n    return value\n",
            "python",
            [],
            [first, duplicate],
        )

        self.assertEqual(result["score"], 88)
        self.assertEqual(len(result["factors"]), 1)

    def test_uncertain_ai_only_findings_do_not_reduce_score(self):
        finding = {
            "title": "Possible issue",
            "line": 1,
            "severity": "critical",
            "category": "security",
            "source": "ai",
            "confidence": "medium",
        }
        result = calculate_quality_score(
            "x = 1\n", "javascript", [finding], [], ai_review_validated=True
        )

        self.assertEqual(result["score"], 100)
        self.assertFalse(result["metrics"]["complexity_measurable"])

    def test_unvalidated_ai_findings_are_excluded_even_at_high_confidence(self):
        finding = {
            "title": "Possible null dereference",
            "line": 1,
            "severity": "error",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }
        result = calculate_quality_score("x = 1\n", "java", [finding], [])
        self.assertEqual(result["score"], 100)

    def test_non_ai_source_is_not_eligible_for_ai_penalties(self):
        finding = {
            "title": "Possible null dereference",
            "line": 1,
            "severity": "error",
            "category": "correctness",
            "source": "unrecognized-ai-source",
            "confidence": "high",
        }
        result = calculate_quality_score(
            "x = 1\n", "java", [finding], [], ai_review_validated=True
        )
        self.assertEqual(result["score"], 100)

    def test_malformed_ai_findings_are_excluded(self):
        findings = [
            {
                "title": "Out of range finding",
                "line": 99,
                "severity": "critical",
                "category": "security",
                "source": "ai",
                "confidence": "high",
            },
            {
                "title": "Invalid severity",
                "line": 1,
                "severity": "urgent",
                "category": "security",
                "source": "ai",
                "confidence": "high",
            },
        ]
        result = calculate_quality_score(
            "x = 1\n", "java", findings, [], ai_review_validated=True
        )
        self.assertEqual(result["score"], 100)

    def test_static_and_paraphrased_ai_duplicate_is_scored_once_static_preferred(self):
        static_finding = {
            "title": "Possible division by zero",
            "line": 4,
            "severity": "warning",
            "category": "quality",
            "source": "tree_sitter",
        }
        ai_finding = {
            "title": "Division by zero risk when marks.length is zero",
            "line": 4,
            "severity": "critical",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }
        result = calculate_quality_score(
            "class Student {}\nint total = 1;\nint[] marks = {1};\naverage = total / marks.length\n",
            "java",
            [ai_finding],
            [static_finding],
            ai_review_validated=True,
        )
        self.assertEqual(result["score"], 95)
        finding_factors = [factor for factor in result["factors"] if "points (" in factor]
        self.assertEqual(len(finding_factors), 1)
        self.assertIn("Static finding", finding_factors[0])

    def test_distinct_same_line_static_and_ai_findings_both_affect_score(self):
        static_finding = {
            "title": "Possible division by zero",
            "line": 4,
            "severity": "warning",
            "category": "correctness",
            "source": "tree_sitter",
        }
        ai_finding = {
            "title": "Null dereference of student.name during uppercasing",
            "line": 4,
            "severity": "error",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }
        result = calculate_quality_score(
            "class Student {}\nint total = 1;\nint[] marks = {1};\nvalue = total / marks.length\n",
            "java",
            [ai_finding],
            [static_finding],
            ai_review_validated=True,
        )
        self.assertEqual(result["score"], 83)
        finding_factors = [factor for factor in result["factors"] if "points (" in factor]
        self.assertEqual(len(finding_factors), 2)

    def test_medium_and_low_confidence_ai_findings_are_excluded(self):
        findings = [
            {
                "title": f"Possible issue {confidence}",
                "line": line,
                "severity": "critical",
                "category": "security",
                "source": "ai",
                "confidence": confidence,
            }
            for line, confidence in ((1, "medium"), (2, "low"))
        ]
        result = calculate_quality_score(
            "x = 1\ny = 2\n", "java", findings, [], ai_review_validated=True
        )
        self.assertEqual(result["score"], 100)

    def test_ai_cannot_claim_static_source_to_bypass_confidence_filter(self):
        finding = {
            "title": "Unverified concern",
            "line": 1,
            "severity": "critical",
            "category": "security",
            "source": "unrecognized-ai-source",
            "confidence": "medium",
        }
        result = calculate_quality_score("x = 1\n", "javascript", [finding], [])

        self.assertEqual(result["score"], 100)

    def test_python_complexity_metric_reduces_maintainability(self):
        branches = "\n".join(f"    if value == {n}:\n        return {n}" for n in range(11))
        code = f"def choose(value):\n{branches}\n    return None\n"
        result = calculate_quality_score(code, "python", [], [])

        self.assertEqual(result["metrics"]["max_cyclomatic_complexity"], 12)
        self.assertEqual(result["categories"]["maintainability"], 96)
        self.assertEqual(result["score"], 96)

    def test_complexity_finding_is_not_penalized_twice(self):
        branches = "\n".join(f"    if value == {n}:\n        return {n}" for n in range(11))
        code = f"def choose(value):\n{branches}\n    return None\n"
        issue = {
            "title": "Too many branches",
            "line": 1,
            "severity": "warning",
            "category": "complexity",
            "source": "pylint",
        }
        result = calculate_quality_score(code, "python", [], [issue])

        self.assertEqual(result["score"], 96)

    def test_project_score_counts_identical_same_language_source_once(self):
        finding = {
            "title": "Possible division by zero",
            "line": 2,
            "severity": "warning",
            "category": "quality",
            "source": "tree_sitter_semantic",
        }
        source = "function calculate(value) {\n  return value / 0;\n}\n"
        result = calculate_project_quality_score([
            {
                "path": "src/main.js",
                "language": "javascript",
                "code": source,
                "static_issues": [finding],
            },
            {
                "path": "copy/main.js",
                "language": "javascript",
                "code": source,
                "static_issues": [finding],
            },
        ])

        self.assertEqual(result["score"], 95)
        self.assertEqual(result["metrics"]["analyzed_files"], 2)
        self.assertEqual(result["files"][0]["language"], "javascript")
        self.assertEqual(result["files"][0]["score"], 95)
        self.assertEqual(result["files"][1]["duplicate_of"], "src/main.js")
        self.assertEqual(result["files"][1]["score"], 95)

    def test_project_score_does_not_merge_identical_source_across_languages(self):
        finding = {
            "title": "Possible division by zero",
            "line": 1,
            "severity": "warning",
            "category": "quality",
            "source": "tree_sitter_semantic",
        }
        source = "value / 0\n"
        result = calculate_project_quality_score([
            {
                "path": "src/main.js",
                "language": "javascript",
                "code": source,
                "static_issues": [finding],
            },
            {
                "path": "src/main.ts",
                "language": "typescript",
                "code": source,
                "static_issues": [finding],
            },
        ])

        self.assertEqual(result["score"], 90)
        self.assertNotIn("duplicate_of", result["files"][1])

    def test_project_score_includes_only_accepted_high_confidence_ai_findings(self):
        finding = {
            "title": "Possible null dereference",
            "line": 2,
            "severity": "error",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }
        code = "class Student {}\nstudent.getName().toUpperCase();\n"
        result = calculate_project_quality_score([
            {
                "path": "Student.java",
                "language": "java",
                "code": code,
                "static_issues": [],
                "ai_issues": [finding],
                "ai_available": True,
            },
            {
                "path": "Other.java",
                "language": "java",
                "code": "class Other {}\nvalue = 1;\n",
                "static_issues": [],
                "ai_issues": [finding],
                "ai_available": False,
            },
        ])
        self.assertEqual(result["score"], 88)
        self.assertIn("accepted, grounded, high-confidence AI findings", result["method"]["notes"])


if __name__ == "__main__":
    unittest.main()
