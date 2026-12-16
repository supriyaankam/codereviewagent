import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app.routers import review as review_router
from app.routers import reviews as reviews_router
from app.schemas import ReviewRequest


class ReviewEndpointTests(unittest.TestCase):
    def _assert_review_rejected_before_analysis(
        self,
        body,
        expected_code,
        status_code,
        expected_detected_language=None,
    ):
        with (
            patch.object(review_router, "firebase_available") as firebase,
            patch.object(review_router, "analyze_code") as analyze,
            patch.object(review_router, "run_ai_review") as ai_review,
            patch.object(review_router, "calculate_quality_score") as score,
            patch.object(review_router, "create_code_review") as persist,
        ):
            with self.assertRaises(HTTPException) as error:
                review_router.full_review(body, authenticated_user="test-user")

        self.assertEqual(error.exception.status_code, status_code)
        self.assertEqual(error.exception.detail["code"], expected_code)
        self.assertEqual(error.exception.detail["selected_language"], body.language)
        if expected_detected_language is not None:
            self.assertEqual(
                error.exception.detail["detected_language"],
                expected_detected_language,
            )
        firebase.assert_not_called()
        analyze.assert_not_called()
        ai_review.assert_not_called()
        score.assert_not_called()
        persist.assert_not_called()

    def test_javascript_review_returns_detected_language(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="JavaScript",
            code='console.log("hello");',
        )
        static_result = {
            "language": "javascript",
            "issues": [],
            "summary": {"counts": {"total": 0}},
            "supported": True,
            "has_syntax_error": False,
        }
        ai_result = {
            "overall_risk": "info",
            "summary": "No findings reported.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "analyze_code", return_value=static_result),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(review_router, "create_code_review", return_value={"id": "javascript-review"}),
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        self.assertEqual(response.detected_language, "javascript")
        self.assertEqual(response.language_validation_status, "matched")

    def test_javascript_selected_for_c_code_is_rejected_before_analysis(self):
        self._assert_review_rejected_before_analysis(
            ReviewRequest(
                user_id="test-user",
                project_name="demo",
                language="JavaScript",
                code="int main(void) { return _Generic(0, int: 1, default: 0); }",
            ),
            "language_mismatch",
            422,
            "c",
        )

    def test_python_selected_for_java_code_is_rejected_before_analysis(self):
        self._assert_review_rejected_before_analysis(
            ReviewRequest(
                user_id="test-user",
                project_name="demo",
                language="Python",
                code=(
                    'public class Main { public static void main(String[] args) { '
                    'System.out.println("hello"); } }'
                ),
            ),
            "language_mismatch",
            422,
            "java",
        )

    def test_ambiguous_typescript_requires_confirmation_before_analysis(self):
        self._assert_review_rejected_before_analysis(
            ReviewRequest(
                user_id="test-user",
                project_name="demo",
                language="JavaScript",
                code="const count: number = 1;",
            ),
            "language_ambiguous",
            409,
        )

    def test_confirmed_ambiguous_language_continues_review(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="JavaScript",
            code="const count: number = 1;",
            language_confirmed=True,
        )
        static_result = {
            "language": "javascript",
            "issues": [],
            "summary": {"counts": {"total": 0}},
            "supported": True,
            "has_syntax_error": False,
        }
        ai_result = {
            "overall_risk": "info",
            "summary": "No findings reported.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "analyze_code", return_value=static_result) as analyze,
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result) as ai_review,
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(
                review_router,
                "create_code_review",
                return_value={"id": "confirmed-review"},
            ) as persist,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        self.assertEqual(response.detected_language, "javascript")
        self.assertEqual(response.language_validation_status, "confirmed_ambiguous")
        self.assertTrue(response.saved_to_db)
        analyze.assert_called_once()
        ai_review.assert_called_once()
        persist.assert_called_once()

    def test_java_return_book_finding_survives_review_endpoint_serialization(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="Library Book Management",
            language="Java",
            language_confirmed=True,
            code=(
                "public class Book {\n"
                "    private boolean isBorrowed;\n"
                "    public void returnBook() {\n"
                "        if (isBorrowed) {\n"
                "            this.isBorrowed = true;\n"
                "        }\n"
                "    }\n"
                "}\n"
            ),
        )
        ai_result = {
            "overall_risk": "info",
            "summary": "No AI findings reported.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(
                review_router,
                "create_code_review",
                return_value={"id": "java-return-book-review"},
            ) as persist,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        finding = next(
            issue for issue in response.static_issues
            if issue.title == "Borrowed state remains true after returnBook"
        )
        self.assertEqual(response.detected_language, "java")
        self.assertEqual(response.language_validation_status, "confirmed_ambiguous")
        self.assertTrue(response.static_supported)
        self.assertEqual(response.static_metadata["language"], "java")
        self.assertEqual(finding.line, 5)
        self.assertEqual(finding.category, "correctness")
        self.assertLess(response.quality_score["score"], 100)
        self.assertEqual(response.total_issue_count, 1)

        serialized = jsonable_encoder(response)
        self.assertEqual(serialized["static_issues"][0]["title"], finding.title)
        self.assertEqual(
            persist.call_args.kwargs["review_data"]["static_issues"][0]["title"],
            finding.title,
        )

    def test_cpp_guarded_arithmetic_finding_survives_review_endpoint(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="Reservoir Capacity",
            language="C++",
            code=(
                "#include <iostream>\n"
                "class Reservoir {\n"
                "    unsigned int remaining;\n"
                "public:\n"
                "    void reduce(unsigned int delta) {\n"
                "        if (delta > 0 && delta <= this->remaining) {\n"
                "            this->remaining = delta - this->remaining;\n"
                "        }\n"
                "    }\n"
                "};\n"
                "int main() { return 0; }\n"
            ),
        )
        ai_result = {
            "overall_risk": "info",
            "summary": "No AI findings reported.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(
                review_router,
                "create_code_review",
                return_value={"id": "cpp-state-update-review"},
            ) as persist,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        finding = next(
            issue for issue in response.static_issues
            if issue.title == "State update reverses a guarded difference"
        )
        self.assertEqual(response.detected_language, "cpp")
        self.assertTrue(response.static_supported)
        self.assertEqual(finding.line, 7)
        self.assertEqual(finding.category, "correctness")
        self.assertEqual(finding.severity, "warning")
        self.assertLess(response.quality_score["score"], 100)
        self.assertEqual(response.total_issue_count, 1)

        serialized = jsonable_encoder(response)
        self.assertEqual(serialized["static_issues"][0]["title"], finding.title)
        self.assertEqual(
            persist.call_args.kwargs["review_data"]["static_issues"][0]["title"],
            finding.title,
        )

    def test_whitespace_only_code_is_rejected_before_analysis(self):
        self._assert_review_rejected_before_analysis(
            ReviewRequest(
                user_id="test-user",
                project_name="demo",
                language="JavaScript",
                code=" \n\t ",
            ),
            "empty_code",
            422,
        )

    def test_unsupported_language_is_rejected_before_analysis(self):
        self._assert_review_rejected_before_analysis(
            ReviewRequest(
                user_id="test-user",
                project_name="demo",
                language="Fortran",
                code="program hello\nend program hello",
            ),
            "unsupported_language",
            422,
        )

    def test_review_includes_enabled_team_standard_finding(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="python",
            code='api_key = "sk_live_FAKE_KEY_1234567890"\n',
        )
        standard = {
            "id": "credential-rule",
            "title": "Never hardcode credentials",
            "description": "Never hardcode API keys.",
            "category": "security",
            "severity": "critical",
            "recommended_solution": "Use an environment variable.",
            "enabled": True,
            "created_by": "test-user",
            "project_id": "global",
        }
        finding = {
            "category": "security",
            "severity": "critical",
            "title": "[Team Standard] Never hardcode credentials",
            "description": "This line assigns a literal credential value in source code.",
            "recommendation": "Use an environment variable.",
            "line": 1,
            "source": "team_standard",
            "column": 1,
            "team_standard": True,
            "standard_id": "credential-rule",
            "standard_name": "Never hardcode credentials",
        }
        static_result = {
            "issues": [finding],
            "summary": {"counts": {"total": 1, "critical": 1}, "by_category": {"security": 1}},
            "supported": True,
            "has_syntax_error": False,
        }
        ai_result = {
            "overall_risk": "critical",
            "summary": "A team policy was violated.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[standard]),
            patch.object(review_router, "analyze_code", return_value=static_result) as analyze,
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(review_router, "create_code_review", return_value={"id": "review"}),
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        self.assertTrue(response.static_issues[0].team_standard)
        self.assertEqual(response.static_issues[0].standard_name, "Never hardcode credentials")
        self.assertEqual(analyze.call_args.kwargs["team_standards"], [standard])

    def test_review_response_includes_deterministic_score(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="python",
            code='"""Module."""\n\ndef add(left, right):\n    """Add values."""\n    return left + right\n',
        )
        static_result = {
            "issues": [],
            "language": "python",
            "summary": {
                "counts": {"total": 0},
                "by_category": {},
                "by_source": {},
            },
            "supported": True,
            "has_syntax_error": False,
        }
        ai_result = {
            "overall_risk": "info",
            "summary": "No findings reported.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "analyze_code", return_value=static_result),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(review_router, "create_code_review", return_value={"id": "test-review"}) as persist_review,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        self.assertEqual(response.quality_score["score"], 100)
        self.assertEqual(
            persist_review.call_args.kwargs["review_data"]["quality_score"],
            response.quality_score,
        )
        self.assertTrue(response.saved_to_db)
        self.assertEqual(response.review_id, "test-review")
        self.assertTrue(response.ai_available)
        self.assertTrue(response.static_supported)
        self.assertEqual(response.static_metadata, {
            "language": "python",
            "supported": True,
            "has_syntax_error": False,
            "summary": static_result["summary"],
        })
        self.assertFalse(response.ai_code_truncated)
        saved_review = persist_review.call_args.kwargs
        self.assertEqual(saved_review["code"], body.code)
        review_data = saved_review["review_data"]
        self.assertEqual(review_data["source_code"], body.code)
        self.assertEqual(review_data["user_id"], body.user_id)
        self.assertEqual(review_data["ai_summary"], ai_result["summary"])
        self.assertEqual(review_data["status"], "completed")
        self.assertEqual(review_data["analysis_status"], "completed")
        self.assertEqual(review_data["total_issue_count"], 0)
        self.assertEqual(saved_review["review_data"]["static_summary"], static_result["summary"])
        self.assertTrue(saved_review["review_data"]["static_supported"])
        self.assertEqual(saved_review["review_data"]["static_metadata"], response.static_metadata)
        self.assertIn("completed_at", saved_review["review_data"])
        self.assertEqual(saved_review["review_data"]["feedback"], [])
        self.assertIsNone(saved_review["review_data"]["auto_fix"])

    def test_rate_limited_static_review_is_partial_and_keeps_findings(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="python",
            code="value = 1\n",
        )
        finding = {
            "title": "Static finding",
            "severity": "warning",
            "category": "quality",
            "description": "A static issue.",
            "recommendation": "Fix the issue.",
            "line": 1,
            "source": "ast",
        }
        static_result = {
            "issues": [finding],
            "summary": {"counts": {"total": 1, "warning": 1}},
            "supported": True,
            "language": "python",
        }
        ai_result = {
            "overall_risk": "medium",
            "summary": "AI review unavailable.",
            "issues": [],
            "static_issues": [finding],
            "ai_available": False,
            "fallback_reason": "Groq rate limit reached. Retry after approximately 30 seconds.",
            "failure_category": "rate_limited",
            "retry_after_at": "2030-01-01T00:00:30+00:00",
        }
        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "analyze_code", return_value=static_result),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(
                review_router,
                "create_code_review",
                return_value={"id": "static-only"},
            ) as persist,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        review_data = persist.call_args.kwargs["review_data"]
        self.assertFalse(response.ai_available)
        self.assertEqual(response.ai_failure_category, "rate_limited")
        self.assertEqual(response.ai_retry_after_at, "2030-01-01T00:00:30+00:00")
        self.assertEqual(response.ai_issues, [])
        self.assertEqual([issue.title for issue in response.static_issues], ["Static finding"])
        self.assertEqual(review_data["ai_issues"], [])
        self.assertEqual(review_data["static_issues"], [finding])
        self.assertEqual(review_data["status"], "partial")
        self.assertEqual(review_data["analysis_status"], "partial")
        self.assertEqual(review_data["ai_retry_after_at"], "2030-01-01T00:00:30+00:00")
        self.assertEqual(review_data["total_issue_count"], 1)
        self.assertEqual(review_data["warning_count"], 1)
        self.assertEqual(len(persist.call_args.kwargs["linked_issues"]), 1)

    def test_failed_static_and_ai_analysis_does_not_invent_score_or_counts(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="Python",
            code="value = 1\n",
        )
        ai_result = {
            "overall_risk": None,
            "summary": "AI review unavailable.",
            "issues": [],
            "static_issues": [],
            "ai_available": False,
            "fallback_reason": "Groq returned invalid JSON.",
            "failure_category": "response_json",
        }
        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "analyze_code", side_effect=RuntimeError("analyzer failed")),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(review_router, "calculate_quality_score") as calculate_score,
            patch.object(
                review_router,
                "create_code_review",
                return_value={"id": "failed-review"},
            ) as persist,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        review_data = persist.call_args.kwargs["review_data"]
        self.assertEqual(response.analysis_status, "failed")
        self.assertIsNone(response.quality_score)
        calculate_score.assert_not_called()
        self.assertIsNone(response.overall_risk)
        self.assertIsNone(response.total_issue_count)
        self.assertIsNone(response.static_supported)
        self.assertIsNone(review_data["quality_score"])
        self.assertIsNone(review_data["total_issue_count"])
        self.assertEqual(review_data["static_analysis_error"], "analyzer_error")
        self.assertEqual(review_data["status"], "failed")
        self.assertEqual(review_data["ai_failure_category"], "response_json")

    def test_auto_fix_reanalysis_uses_corrected_source_and_keeps_unresolved_findings(self):
        source = "def parse(value=[]):\n    return value\n"
        corrected = "def parse(value=[]):\n    return value\n# attempted fix did not resolve the finding\n"
        finding = {
            "title": "Mutable default argument",
            "severity": "warning",
            "category": "quality",
            "line": 1,
            "source": "ast",
        }
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="python",
            source_language="python",
            issues=[finding],
        )
        with (
            patch.object(reviews_router, "auto_fix_finding", return_value={
                "fixed_code": corrected,
                "changes": [],
                "summary": "Attempted a correction.",
                "ai_available": True,
                "source_language": "python",
                "target_language": "python",
                "is_conversion": False,
            }),
            patch.object(reviews_router, "analyze_code", return_value={
                "issues": [finding],
                "summary": {"counts": {"total": 1, "warning": 1}},
                "supported": True,
                "has_syntax_error": False,
                "language": "python",
            }) as analyze,
        ):
            response = reviews_router.fix_review_route(
                body,
                _authenticated_user="test-user",
            )

        self.assertEqual(analyze.call_args.kwargs["code"], corrected)
        self.assertNotEqual(analyze.call_args.kwargs["code"], source)
        self.assertEqual(response.reanalysis["issues"], [finding])
        self.assertIn("still has selected finding", response.validation["message"])

    def test_salary_review_retries_unused_credential_and_preserves_empty_list_semantics(self):
        from app.services.code_analyzer import analyze_code

        source = (
            "def calculate_salary(basic_salary, bonus, deductions=[]):\n"
            '    password = "admin123"\n'
            "    temp = basic_salary\n"
            "\n"
            "    total_salary = basic_salary + bonus\n"
            "    final_salary = total_salary - deductions[0]\n"
            "\n"
            "    deductions.append(1000)\n"
            "\n"
            '    print("Employee salary calculated")\n'
            "    return final_salary\n"
            "\n"
            "salary = calculate_salary(30000, 5000, [2000])\n"
            'print("Final Salary:", salary)\n'
        )
        first_proposal = (
            "def calculate_salary(basic_salary, bonus, deductions=None):\n"
            "    import os\n"
            "    password = os.getenv('ADMIN_PASSWORD')\n"
            "    if deductions is None:\n"
            "        deductions = []\n"
            "\n"
            "    total_salary = basic_salary + bonus\n"
            "    final_salary = total_salary - deductions[0]\n"
            "\n"
            "    deductions.append(1000)\n"
            "\n"
            '    print("Employee salary calculated")\n'
            "    return final_salary\n"
            "\n"
            "salary = calculate_salary(30000, 5000, [2000])\n"
            'print("Final Salary:", salary)\n'
        )
        valid_retry = (
            "def calculate_salary(basic_salary, bonus, deductions=None):\n"
            "    if deductions is None:\n"
            "        deductions = []\n"
            "\n"
            "    total_salary = basic_salary + bonus\n"
            "    deduction = deductions[0] if deductions else 0\n"
            "    final_salary = total_salary - deduction\n"
            "\n"
            "    deductions.append(1000)\n"
            "\n"
            '    print("Employee salary calculated")\n'
            "    return final_salary\n"
            "\n"
            "salary = calculate_salary(30000, 5000, [2000])\n"
            'print("Final Salary:", salary)\n'
        )
        static_findings = [
            {
                "title": "Hardcoded password assignment",
                "description": "Possible hardcoded secret detected.",
                "severity": "critical",
                "category": "security",
                "source": "secrets",
                "line": 2,
            },
            {
                "title": "Mutable default argument",
                "description": "The default list is shared across calls.",
                "severity": "warning",
                "category": "quality",
                "source": "ast",
                "line": 1,
            },
            {
                "title": "[W0102] dangerous-default-value",
                "description": "Dangerous default value [] as argument",
                "severity": "warning",
                "category": "quality",
                "source": "pylint",
                "line": 1,
            },
            {
                "title": "[W0612] unused-variable",
                "description": "Unused variable 'temp'",
                "severity": "warning",
                "category": "unused",
                "source": "pylint",
                "line": 3,
            },
        ]
        index_finding = {
            "title": "Potential IndexError",
            "description": "An empty deductions list has no first item.",
            "recommendation": "Treat an empty deductions list as no deduction.",
            "severity": "warning",
            "category": "correctness",
            "source": "ai",
            "line": 6,
        }
        issues = [*static_findings, index_finding]
        saved_review = {
            "static_issues": static_findings,
            "static_supported": True,
            "static_metadata": {"has_syntax_error": False},
        }
        first_analysis = analyze_code("python", first_proposal)
        retry_analysis = analyze_code("python", valid_retry)
        first_validation = reviews_router._fix_validation(
            issues,
            {
                "issues": static_findings,
                "supported": True,
                "has_syntax_error": False,
            },
            first_analysis,
            "python",
            code_changed=True,
        )
        self.assertEqual(first_validation["status"], "failed")
        self.assertEqual(first_validation["introduced_unused_findings"], 1)
        self.assertIn(
            "Unused variable 'password'",
            next(
                issue["description"]
                for issue in first_analysis["issues"]
                if issue["title"] == "[W0612] unused-variable"
            ),
        )
        first_result = {
            "fixed_code": first_proposal,
            "changes": [],
            "summary": "First proposal.",
            "ai_available": True,
            "source_language": "python",
            "target_language": "python",
            "is_conversion": False,
        }
        retry_result = {**first_result, "fixed_code": valid_retry}
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="python",
            source_language="python",
            issues=issues,
        )

        with (
            patch.object(reviews_router, "_verify_fix_selection_for_review", return_value=saved_review),
            patch.object(reviews_router, "auto_fix_findings", return_value=first_result),
            patch.object(reviews_router, "auto_fix_code", return_value=retry_result) as retry_fix,
            patch.object(reviews_router, "analyze_code", side_effect=[first_analysis, retry_analysis]),
        ):
            response = reviews_router.fix_review_route(
                body,
                _authenticated_user="test-user",
            )

        retry_feedback = retry_fix.call_args.kwargs["validation_feedback"]
        self.assertEqual(retry_fix.call_args.kwargs["code"], source)
        self.assertIn("[W0612] unused-variable", retry_feedback)
        self.assertIn("password", retry_feedback)
        self.assertNotIn("admin123", retry_feedback)
        self.assertEqual(response.fixed_code, valid_retry)
        self.assertEqual(response.validation["introduced_findings"], 0)
        self.assertEqual(response.validation["unresolved_unused_findings"], 0)
        self.assertNotIn("os.getenv", response.fixed_code)
        self.assertIn("deductions[0] if deductions else 0", response.fixed_code)
        self.assertIn("deductions.append(1000)", response.fixed_code)

    def test_bulk_c_autofix_reports_unlocated_findings_as_unmodified(self):
        source = (
            "int calculate(int input) {\n"
            "    int adjusted = input;\n"
            "    return adjusted;\n"
            "}\n"
            "int untouched(void) {\n"
            "    return 9;\n"
            "}\n"
        )
        corrected = source.replace(
            "int adjusted = input;", "int adjusted = input + 1;"
        )
        findings = [
            {"title": "Located calculation", "line": 2, "severity": "warning"},
            {"title": "Unlocated review finding", "line": 0, "severity": "warning"},
        ]
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="c",
            source_language="c",
            issues=findings,
        )
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": "    int adjusted = input + 1;",
                "changes": [],
                "summary": "Corrected the calculation.",
            })))
        ])
        with (
            patch("app.services.auto_fix_service._get_client", return_value=client),
            patch.object(reviews_router, "analyze_code", return_value={
                "issues": [],
                "summary": {"counts": {"total": 0}},
                "supported": True,
                "has_syntax_error": False,
                "language": "c",
            }),
        ):
            response = reviews_router.fix_review_route(
                body,
                _authenticated_user="test-user",
            )

        self.assertEqual(response.fixed_code, corrected)
        self.assertTrue(response.ai_available)
        self.assertEqual(response.validation["unmodified_findings_without_regions"], 1)
        self.assertIn(
            "without parser-validated source regions were not modified",
            response.validation["message"],
        )

    def test_review_persists_unsupported_analyzer_metadata_and_message(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="JavaScript",
            code="const value = 1;\n",
            language_confirmed=True,
        )
        static_result = {
            "language": "javascript",
            "issues": [],
            "summary": {
                "counts": {"total": 0},
                "by_category": {},
                "by_source": {},
            },
            "supported": False,
            "has_syntax_error": False,
            "message": "Static analyzer does not support JavaScript.",
        }
        ai_result = {
            "overall_risk": "info",
            "summary": "No findings reported.",
            "issues": [],
            "ai_available": True,
        }

        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "analyze_code", return_value=static_result),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value=ai_result),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(review_router, "calculate_quality_score") as calculate_score,
            patch.object(
                review_router,
                "create_code_review",
                return_value={"id": "unsupported-review"},
            ) as persist_review,
        ):
            response = review_router.full_review(body, authenticated_user="test-user")

        expected_metadata = {
            "language": "javascript",
            "supported": False,
            "has_syntax_error": False,
            "summary": static_result["summary"],
            "message": static_result["message"],
        }
        self.assertEqual(response.static_metadata, expected_metadata)
        self.assertEqual(
            persist_review.call_args.kwargs["review_data"]["static_metadata"],
            expected_metadata,
        )
        self.assertFalse(response.static_supported)
        self.assertIsNone(response.quality_score)
        calculate_score.assert_not_called()

    def test_review_persistence_failure_returns_error_instead_of_success(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="python",
            code="value = 1\n",
        )
        with (
            patch.object(review_router, "firebase_available", return_value=True),
            patch.object(review_router, "get_team_standards_for_user", return_value=[]),
            patch.object(review_router, "analyze_code", return_value={
                "issues": [],
                "summary": {"counts": {"total": 0}},
                "supported": True,
                "has_syntax_error": False,
            }),
            patch.object(review_router, "retrieve_relevant_experiences", return_value=[]),
            patch.object(review_router, "run_ai_review", return_value={
                "overall_risk": "info",
                "summary": "No issues found.",
                "issues": [],
                "ai_available": True,
            }),
            patch.object(review_router, "memory_status", return_value={"available": False}),
            patch.object(
                review_router,
                "create_code_review",
                side_effect=RuntimeError("Firestore write unavailable"),
            ),
        ):
            with self.assertRaises(HTTPException) as error:
                review_router.full_review(body, authenticated_user="test-user")

        self.assertEqual(error.exception.status_code, 503)
        self.assertIn("could not be saved to Firestore", error.exception.detail)

    def test_review_without_firestore_fails_before_analysis(self):
        body = ReviewRequest(
            user_id="test-user",
            project_name="demo",
            language="python",
            code="value = 1\n",
        )
        with (
            patch.object(review_router, "firebase_available", return_value=False),
            patch.object(review_router, "analyze_code") as analyze,
        ):
            with self.assertRaises(HTTPException) as error:
                review_router.full_review(body, authenticated_user="test-user")

        self.assertEqual(error.exception.status_code, 503)
        analyze.assert_not_called()

    def test_large_individual_finding_uses_targeted_fix_route(self):
        source = "def check(value):\n    return value / 0\n" + ("# context\n" * 2_000)
        issue = {
            "title": "Possible division by zero",
            "line": 2,
            "severity": "warning",
            "category": "correctness",
            "source": "pylint",
        }
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="python",
            source_language="python",
            issues=[issue],
            filename="src/check.py",
        )
        fix_result = {
            "fixed_code": source.replace("return value / 0", "return value"),
            "changes": [],
            "summary": "Updated the selected function.",
            "ai_available": True,
            "source_language": "python",
            "target_language": "python",
            "is_conversion": False,
            "original_region": "def check(value):\n    return value / 0\n",
            "replacement_region": "def check(value):\n    return value\n",
            "patch_start_line": 1,
            "patch_end_line": 2,
        }

        with patch.object(reviews_router, "auto_fix_finding", return_value=fix_result) as targeted_fix:
            with patch.object(
                reviews_router,
                "analyze_code",
                return_value={"issues": [], "supported": True, "has_syntax_error": False},
            ):
                response = reviews_router.fix_review_route(body, _authenticated_user="user-1")

        self.assertEqual(targeted_fix.call_args.kwargs["code"], source)
        self.assertEqual(targeted_fix.call_args.kwargs["issue"], issue)
        self.assertEqual(response.original_region, fix_result["original_region"])
        self.assertEqual(response.proposed_region, fix_result["replacement_region"])
        self.assertEqual(response.line_range, {"start": 1, "end": 2})

    def test_java_and_javascript_fix_claims_are_limited_to_reanalysis_results(self):
        examples = (
            ("Java", "class Sample { int value = 1; }\n", "class Sample { int value = 2; }\n"),
            ("JavaScript", "const value = 1;\n", "const value = 2;\n"),
        )
        for language, source, corrected in examples:
            for resolved in (True, False):
                with self.subTest(language=language, resolved=resolved):
                    finding = {
                        "title": "Possible invalid value",
                        "line": 1,
                        "severity": "warning",
                        "category": "correctness",
                        "source": "tree_sitter",
                    }
                    body = reviews_router.ReviewFixRequest(
                        code=source,
                        language=language,
                        source_language=language,
                        issues=[finding],
                    )
                    fix_result = {
                        "fixed_code": corrected,
                        "changes": [{
                            "issue": "MODEL CLAIMED UNVERIFIED CHANGE",
                            "change": "The model claimed this, but it is not evidence.",
                        }],
                        "summary": "MODEL CLAIMED EVERY FINDING WAS FIXED",
                        "ai_available": True,
                        "source_language": language,
                        "target_language": language,
                        "is_conversion": False,
                    }
                    after_issues = [] if resolved else [finding]
                    with (
                        patch.object(reviews_router, "auto_fix_finding", return_value=fix_result),
                        patch.object(
                            reviews_router,
                            "analyze_code",
                            side_effect=[
                                {
                                    "issues": [finding],
                                    "supported": True,
                                    "has_syntax_error": False,
                                    "language": language.lower(),
                                },
                                {
                                    "issues": after_issues,
                                    "supported": True,
                                    "has_syntax_error": False,
                                    "language": language.lower(),
                                },
                            ],
                        ) as analyze,
                    ):
                        response = reviews_router.fix_review_route(
                            body, _authenticated_user="test-user"
                        )

                    self.assertEqual(analyze.call_args.kwargs["language"], language)
                    self.assertEqual(response.fixed_code, corrected)
                    self.assertEqual(len(response.proposed_changes), 1)
                    self.assertEqual(
                        (
                            response.proposed_changes[0].line,
                            response.proposed_changes[0].original,
                            response.proposed_changes[0].fixed,
                        ),
                        (1, source.rstrip("\n"), corrected.rstrip("\n")),
                    )
                    self.assertNotIn("MODEL CLAIMED", response.summary)
                    self.assertNotIn("MODEL CLAIMED", str(response.changes))
                    if resolved:
                        self.assertEqual(len(response.changes), 1)
                        self.assertIn("no longer reported", response.changes[0].change)
                        self.assertEqual(response.validation["status"], "passed")
                    else:
                        self.assertEqual(response.changes, [])
                        self.assertIn("finding(s) remain", response.summary)
                        self.assertEqual(response.validation["status"], "failed")

    def test_unchanged_proposal_is_not_reported_as_a_fix(self):
        source = "const value = 1;\n"
        finding = {
            "title": "Possible invalid value",
            "line": 1,
            "severity": "warning",
            "category": "correctness",
            "source": "tree_sitter",
        }
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="JavaScript",
            source_language="JavaScript",
            issues=[finding],
        )
        fix_result = {
            "fixed_code": source,
            "changes": [{"issue": "claim", "change": "claimed fix"}],
            "summary": "Claimed the problem was fixed.",
            "ai_available": True,
        }
        with (
            patch.object(reviews_router, "auto_fix_finding", return_value=fix_result),
            patch.object(reviews_router, "analyze_code", return_value={
                "issues": [finding], "supported": True, "has_syntax_error": False,
            }),
        ):
            response = reviews_router.fix_review_route(
                body, _authenticated_user="test-user"
            )

        self.assertEqual(response.fixed_code, source)
        self.assertEqual(response.changes, [])
        self.assertEqual(response.proposed_changes, [])
        self.assertIn("No code changes", response.summary)
        self.assertEqual(response.validation["status"], "no_changes")
        self.assertNotIn("was resolved", response.validation["message"].lower())

    def test_selected_finding_absent_from_baseline_is_not_reported_as_resolved(self):
        source = "const value = 1;\n"
        corrected = "const value = 2;\n"
        finding = {
            "title": "Already resolved finding",
            "line": 1,
            "severity": "warning",
            "category": "correctness",
            "source": "tree_sitter",
        }
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="JavaScript",
            source_language="JavaScript",
            issues=[finding],
        )
        with (
            patch.object(reviews_router, "auto_fix_finding", return_value={
                "fixed_code": corrected,
                "changes": [{"issue": "untrusted claim", "change": "untrusted claim"}],
                "ai_available": True,
                "source_language": "JavaScript",
                "target_language": "JavaScript",
            }),
            patch.object(reviews_router, "analyze_code", side_effect=[
                {"issues": [], "supported": True, "has_syntax_error": False},
                {"issues": [], "supported": True, "has_syntax_error": False},
            ]),
        ):
            response = reviews_router.fix_review_route(
                body, _authenticated_user="test-user"
            )

        self.assertEqual(response.validation["status"], "unverified")
        self.assertEqual(response.changes, [])
        self.assertEqual(len(response.proposed_changes), 1)
        self.assertEqual(response.proposed_changes[0].original, "const value = 1;")
        self.assertEqual(response.proposed_changes[0].fixed, "const value = 2;")
        self.assertIn("not present in baseline", response.validation["message"])
        self.assertNotIn("no longer reported", response.summary)

    def test_stale_review_source_and_finding_selection_are_rejected(self):
        finding = {
            "title": "Selected finding",
            "category": "correctness",
            "severity": "warning",
            "line": 1,
            "source": "tree_sitter",
        }
        body = reviews_router.ReviewFixRequest(
            code="const value = 2;\n",
            language="JavaScript",
            source_language="JavaScript",
            issues=[finding],
            review_id="review-1",
        )
        saved_review = {
            "author_id": "user-1",
            "code": "const value = 1;\n",
            "static_issues": [finding],
            "ai_issues": [],
        }
        with (
            patch.object(reviews_router, "firebase_available", return_value=True),
            patch.object(reviews_router, "get_code_review_by_id", return_value=saved_review),
            patch.object(reviews_router, "auto_fix_finding") as generate,
        ):
            with self.assertRaises(HTTPException) as error:
                reviews_router.fix_review_route(body, _authenticated_user="user-1")

        self.assertEqual(error.exception.status_code, 409)
        self.assertIn("source no longer matches", error.exception.detail)
        generate.assert_not_called()

        body.code = saved_review["code"]
        saved_review["static_issues"] = [{
            **finding,
            "title": "Different finding",
        }]
        with (
            patch.object(reviews_router, "firebase_available", return_value=True),
            patch.object(reviews_router, "get_code_review_by_id", return_value=saved_review),
            patch.object(reviews_router, "auto_fix_finding") as generate,
        ):
            with self.assertRaises(HTTPException) as error:
                reviews_router.fix_review_route(body, _authenticated_user="user-1")

        self.assertEqual(error.exception.status_code, 409)
        self.assertIn("does not belong to this review", error.exception.detail)
        generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
