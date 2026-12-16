import json
import unittest
import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException, UploadFile
from app.routers import fix as fix_router
from app.routers.fix import CodeFixRequest, CodeFixValidationRequest
from app.services import auto_fix_service
from app.services.code_analyzer import analyze_code


class BulkAutoFixRouteTests(unittest.TestCase):
    withdraw_source = (
        "def withdraw_money(balance, amount):\n"
        '    password = "bank123"\n'
        "    temp = balance\n"
        "\n"
        "    if amount < 0:\n"
        '        print("Invalid amount")\n'
        "\n"
        "    new_balance = balance - amount\n"
        "\n"
        '    print("Withdrawal successful")\n'
        "    return new_balance\n"
        "\n"
        "print(withdraw_money(5000, 1000))\n"
    )
    withdraw_fixed = (
        "def withdraw_money(balance, amount):\n"
        "\n"
        "    if amount < 0:\n"
        '        raise ValueError("Invalid amount")\n'
        "\n"
        "    new_balance = balance - amount\n"
        "\n"
        '    print("Withdrawal successful")\n'
        "    return new_balance\n"
        "\n"
        "print(withdraw_money(5000, 1000))\n"
    )
    python_transaction_source = (
        "def process_transaction(amount, balance, transactions=[]):\n"
        '    password = "bank123"\n'
        "    var = amount\n"
        "    balance = balance - amount\n"
        "    transactions.append(balance)\n"
        '    print("Transaction completed")\n'
        "    return balance\n"
        "\n"
        "result = process_transaction(500, 200)\n"
        "print(result)\n"
    )
    source = (
        "#include <vector>\n"
        "int sum(const std::vector<int>& values) {\n"
        "  int total = 0;\n"
        "  for (int i = 0; i <= values.size(); ++i) {\n"
        "    total += values[i];\n"
        "  }\n"
        "  return total / values.size();\n"
        "}\n"
        "int unrelated() { return 0; }\n"
    )
    corrected = source.replace(
        "i <= values.size()", "i < values.size()"
    ).replace(
        "return total / values.size();",
        "return values.empty() ? 0 : total / values.size();",
    )

    def run_bulk_request(self, proposed):
        response = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": proposed,
                "changes": [],
                "summary": "Corrected the loop bound and empty-container division.",
            }))),
        ])
        client = Mock()
        client.chat.completions.create.return_value = response
        body = CodeFixRequest(
            code=self.source,
            language="c++",
            filename="code.cpp",
        )
        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = fix_router.fix_code_route(body, authenticated_user="test-user")
        return result, client

    def test_withdraw_proposal_removes_adjacent_findings_and_preserves_static_validation(self):
        response = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": self.withdraw_fixed,
                "changes": [],
                "summary": "Removed unused credentials and rejected negative withdrawals.",
            })))
        ])
        client = Mock()
        client.chat.completions.create.return_value = response
        real_analyze = analyze_code

        def analyze_with_negative_amount_finding(language, code, **kwargs):
            result = real_analyze(language=language, code=code, **kwargs)
            if code == self.withdraw_source:
                result["issues"].append({
                    "title": "Negative withdrawal amounts are not rejected",
                    "description": "A negative amount increases the balance.",
                    "recommendation": "Reject negative amounts before calculating the balance.",
                    "severity": "warning",
                    "category": "quality",
                    "line": 5,
                    "source": "static",
                })
            return result

        body = CodeFixRequest(
            code=self.withdraw_source,
            language="python",
            filename="withdraw.py",
        )
        with (
            patch.object(fix_router, "analyze_code", side_effect=analyze_with_negative_amount_finding),
            patch.object(auto_fix_service, "_get_client", return_value=client),
        ):
            result = fix_router.fix_code_route(body, authenticated_user="test-user")

        self.assertTrue(result.ai_available)
        self.assertEqual(result.proposal_status, "verified")
        self.assertEqual(result.fixed_code, self.withdraw_fixed)
        self.assertEqual(result.validation["status"], "passed")
        self.assertEqual(result.validation["introduced_findings"], 0)
        self.assertEqual(result.validation["unresolved_findings"], 0)
        self.assertGreater(result.change_count, 0)
        self.assertEqual(result.change_count, len(result.changes))
        self.assertNotIn("bank123", result.fixed_code)
        self.assertNotIn("temp =", result.fixed_code)
        self.assertIn('raise ValueError("Invalid amount")', result.fixed_code)
        self.assertNotIn("W0612", str(result.validation))

    def test_rejected_proposal_is_distinct_from_unchanged_response(self):
        source = "value = 1\n"
        issue = {
            "title": "Unsafe value",
            "description": "The value is unsafe.",
            "recommendation": "Use a safe value.",
            "severity": "warning",
            "category": "quality",
            "line": 1,
            "source": "static",
        }
        body = CodeFixRequest(code=source, language="python")
        rejected_result = {
            "fixed_code": source,
            "changes": [],
            "change_count": 0,
            "summary": "The generated changes were rejected; the original source was preserved.",
            "ai_available": False,
            "error": "Source alignment validation rejected the proposal.",
            "proposal_status": "rejected",
        }
        with (
            patch.object(fix_router, "analyze_code", return_value={
                "supported": True,
                "has_syntax_error": False,
                "issues": [issue],
            }),
            patch.object(fix_router, "auto_fix_code", return_value=rejected_result),
        ):
            rejected = fix_router.fix_code_route(body, authenticated_user="test-user")

        self.assertEqual(rejected.fixed_code, source)
        self.assertEqual(rejected.change_count, 0)
        self.assertEqual(rejected.proposal_status, "rejected")
        self.assertEqual(rejected.validation["status"], "failed")

        unchanged_result = {**rejected_result, "proposal_status": "unchanged", "error": None}
        with (
            patch.object(fix_router, "analyze_code", return_value={
                "supported": True,
                "has_syntax_error": False,
                "issues": [issue],
            }),
            patch.object(fix_router, "auto_fix_code", return_value=unchanged_result),
        ):
            unchanged = fix_router.fix_code_route(body, authenticated_user="test-user")

        self.assertEqual(unchanged.fixed_code, source)
        self.assertEqual(unchanged.change_count, 0)
        self.assertEqual(unchanged.proposal_status, "unchanged")

    def test_changed_proposal_with_unavailable_validation_is_inconclusive(self):
        source = "value = 1\n"
        proposed = "value = 2\n"
        issue = {
            "title": "Unsafe value",
            "description": "The value is unsafe.",
            "recommendation": "Use a safe value.",
            "severity": "warning",
            "category": "quality",
            "line": 1,
            "source": "static",
        }
        body = CodeFixRequest(code=source, language="python")
        analysis = {
            "supported": False,
            "has_syntax_error": False,
            "issues": [issue],
        }
        proposal = {
            "fixed_code": proposed,
            "changes": [],
            "change_count": 0,
            "summary": "A proposal was generated.",
            "ai_available": True,
            "error": None,
            "proposal_status": "proposed",
        }
        with (
            patch.object(fix_router, "analyze_code", return_value=analysis),
            patch.object(fix_router, "auto_fix_code", return_value=proposal),
        ):
            result = fix_router.fix_code_route(body, authenticated_user="test-user")

        self.assertEqual(result.fixed_code, proposed)
        self.assertEqual(result.validation["status"], "unverified")
        self.assertEqual(result.proposal_status, "inconclusive")

    def test_bulk_cpp_route_accepts_two_located_fixes_and_scopes_provider_prompt(self):
        with self.assertLogs(level="INFO") as captured:
            result, client = self.run_bulk_request(self.corrected)

        self.assertEqual([issue.line for issue in result.issues], [4, 7])
        self.assertEqual(result.original_code, self.source)
        self.assertTrue(result.ai_available)
        self.assertEqual(result.fixed_code, self.corrected)
        self.assertEqual(result.change_count, len(result.changes))
        self.assertEqual(result.change_count, 2)
        self.assertEqual(client.chat.completions.create.call_count, 1)
        diagnostics = "\n".join(captured.output)
        self.assertIn("request_mode=bulk", diagnostics)
        self.assertIn("findings_received=2", diagnostics)
        self.assertIn("valid_editable_regions=2", diagnostics)
        self.assertIn("provider_called=true", diagnostics)
        self.assertIn("provider_response_received=true", diagnostics)
        self.assertIn("final_source_differs=True", diagnostics)
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("PARSER-VALIDATED EDITABLE REGIONS", prompt)
        self.assertIn("lines 4-6", prompt)
        self.assertIn("lines 7-7", prompt)
        self.assertIn("Preserve all source text outside these ranges", prompt)

    def test_bulk_cpp_route_rejects_an_unrelated_edit_and_preserves_original(self):
        unsafe = self.corrected.replace(
            "int unrelated() { return 0; }",
            "int unrelated() { return 42; }",
        )

        with self.assertLogs(level="WARNING") as captured:
            result, client = self.run_bulk_request(unsafe)

        self.assertEqual(client.chat.completions.create.call_count, 2)
        self.assertFalse(result.ai_available)
        self.assertEqual(result.proposal_status, "rejected")
        self.assertEqual(result.fixed_code, self.source)
        self.assertEqual(result.error, (
            "The generated changes extend beyond the selected finding regions; "
            "the original source was preserved."
        ))
        diagnostics = "\n".join(captured.output)
        self.assertIn("validation_stage=preserved_source_gap_validation", diagnostics)
        self.assertIn("immutable_suffix_changed_or_truncated", diagnostics)
        self.assertIn("final_source_differs=true", diagnostics)
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("smallest possible edits", retry_prompt)
        self.assertIn("including blank lines and separators", retry_prompt)

    def test_route_uses_submitted_source_and_recomputes_stale_diff_metadata(self):
        source = "value = 0\n"
        proposed = "value = 1\n"
        issue = {
            "line": 1,
            "severity": "error",
            "category": "correctness",
            "title": "Incorrect value",
            "description": "The value is incorrect.",
            "recommendation": "Use the corrected value.",
        }
        before = {
            "supported": True,
            "has_syntax_error": False,
            "issues": [issue],
        }
        after = {
            "supported": True,
            "has_syntax_error": False,
            "issues": [],
        }
        stale_result = {
            "original_code": proposed,
            "fixed_code": proposed,
            "changes": [],
            "change_count": 0,
            "summary": "Fix generated.",
            "ai_available": True,
        }
        body = CodeFixRequest(code=source, language="python")

        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "analyze_code", side_effect=[before, after]),
            patch.object(fix_router, "auto_fix_code", return_value=stale_result),
        ):
            result = fix_router.fix_code_route(body, authenticated_user="test-user")

        self.assertEqual(result.original_code, source)
        self.assertEqual(result.fixed_code, proposed)
        self.assertEqual(result.change_count, 1)
        self.assertEqual(len(result.changes), 1)
        self.assertEqual(result.changes[0].original, "value = 0")
        self.assertEqual(result.changes[0].fixed, "value = 1")
        self.assertEqual(result.validation["status"], "passed")

    def test_unchanged_proposal_is_not_reported_as_validated(self):
        issue = {
            "line": 1,
            "severity": "warning",
            "category": "correctness",
            "title": "Unresolved issue",
        }
        analysis = {
            "supported": True,
            "has_syntax_error": False,
            "issues": [issue],
        }

        validation = fix_router._validate_fix_proposal(analysis, analysis)

        self.assertEqual(validation["status"], "failed")
        self.assertFalse(validation["passed"])
        self.assertEqual(validation["unresolved_findings"], 1)

    def test_severity_change_does_not_make_a_matching_finding_look_resolved(self):
        before = {
            "supported": True,
            "has_syntax_error": False,
            "issues": [{
                "title": "Incorrect value",
                "category": "correctness",
                "severity": "critical",
            }],
        }
        after = {
            "supported": True,
            "has_syntax_error": False,
            "issues": [{
                "title": "Incorrect value",
                "category": "style",
                "severity": "warning",
            }],
        }

        validation = fix_router._validate_fix_proposal(before, after)

        self.assertEqual(validation["status"], "failed")
        self.assertEqual(validation["unresolved_findings"], 1)

    def test_unused_hardcoded_credential_is_removed_and_fix_passes_reanalysis(self):
        fixed = (
            "def process_transaction(amount, balance, transactions=None):\n"
            "    if transactions is None:\n"
            "        transactions = []\n"
            "    balance = balance - amount\n"
            "    transactions.append(balance)\n"
            '    print("Transaction completed")\n'
            "    return balance\n"
            "\n"
            "result = process_transaction(500, 200)\n"
            "print(result)\n"
        )
        proposal = {
            "fixed_code": fixed,
            "ai_available": True,
            "summary": "Removed unused assignment and corrected mutable default.",
        }
        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "auto_fix_code", return_value=proposal),
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(
                    code=self.python_transaction_source,
                    language="python",
                ),
                authenticated_user="test-user",
            )

        self.assertEqual(result.fixed_code, fixed)
        self.assertEqual(result.validation["status"], "passed")
        self.assertEqual(result.validation["introduced_findings"], 0)
        self.assertNotIn("password", result.fixed_code)

    def test_unused_environment_variable_proposal_is_rejected(self):
        invalid_proposal = (
            "def process_transaction(amount, balance, transactions=None):\n"
            "    import os\n"
            "    password = os.getenv('BANK_PASSWORD')\n"
            "    balance = balance - amount\n"
            "    if transactions is None:\n"
            "        transactions = []\n"
            "    transactions.append(balance)\n"
            '    print("Transaction completed")\n'
            "    return balance\n"
        )
        proposal = {
            "fixed_code": invalid_proposal,
            "ai_available": True,
            "summary": "Migrated the credential.",
        }
        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "auto_fix_code", return_value=proposal),
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(
                    code=self.python_transaction_source,
                    language="python",
                ),
                authenticated_user="test-user",
            )

        self.assertEqual(result.fixed_code, self.python_transaction_source)
        self.assertEqual(result.validation["status"], "failed")
        self.assertGreater(result.validation["unresolved_unused_findings"], 0)
        self.assertIn("original source was preserved", result.summary)

    def test_new_unused_import_is_rejected_by_reanalysis(self):
        source = "def compute(value):\n    return value\n"
        invalid_proposal = "import os\n\n" + source
        proposal = {
            "fixed_code": invalid_proposal,
            "ai_available": True,
            "summary": "Added an import.",
        }
        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "auto_fix_code", return_value=proposal),
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="python"),
                authenticated_user="test-user",
            )

        self.assertEqual(result.fixed_code, source)
        self.assertEqual(result.validation["status"], "failed")
        self.assertEqual(result.validation["introduced_unused_findings"], 1)

    def test_used_hardcoded_credential_can_migrate_without_losing_usage(self):
        source = (
            'API_KEY = "hardcoded-demo-token"\n'
            "\n"
            "def get_api_key():\n"
            "    return API_KEY\n"
        )
        fixed = (
            "import os\n"
            'API_KEY = os.getenv("API_KEY")\n'
            "\n"
            "def get_api_key():\n"
            "    return API_KEY\n"
        )
        proposal = {
            "fixed_code": fixed,
            "ai_available": True,
            "summary": "Migrated the required credential to the environment.",
        }
        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "auto_fix_code", return_value=proposal),
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="python"),
                authenticated_user="test-user",
            )

        self.assertEqual(result.fixed_code, fixed)
        self.assertEqual(result.validation["status"], "passed")
        self.assertIn("return API_KEY", result.fixed_code)

    def test_salary_fix_retries_unused_credential_and_guards_empty_deductions(self):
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
        invalid_first_proposal = (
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
        valid_retry = invalid_first_proposal.replace(
            "    import os\n    password = os.getenv('ADMIN_PASSWORD')\n",
            "",
        ).replace(
            "    final_salary = total_salary - deductions[0]\n",
            "    deduction = deductions[0] if deductions else 0\n"
            "    final_salary = total_salary - deduction\n",
        )
        proposal = {
            "fixed_code": invalid_first_proposal,
            "ai_available": True,
            "summary": "First attempt.",
        }
        retry = {
            "fixed_code": valid_retry,
            "ai_available": True,
            "summary": "Removed the unused credential assignment.",
        }
        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "auto_fix_code", side_effect=[proposal, retry]) as fix,
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="python"),
                authenticated_user="test-user",
            )

        self.assertEqual(fix.call_count, 2)
        retry_feedback = fix.call_args.kwargs["validation_feedback"]
        self.assertIn("[W0612] unused-variable", retry_feedback)
        self.assertIn("password", retry_feedback)
        self.assertEqual(result.fixed_code, valid_retry)
        self.assertEqual(result.validation["status"], "passed")
        self.assertEqual(result.validation["introduced_findings"], 0)
        self.assertGreater(result.change_count, 0)
        self.assertEqual(result.change_count, len(result.changes))
        self.assertNotIn("os.getenv", result.fixed_code)
        self.assertIn("deductions[0] if deductions else 0", result.fixed_code)
        self.assertIn("deductions.append(1000)", result.fixed_code)

    def test_unsupported_language_never_reaches_the_provider(self):
        source = "let value = 1;"
        with patch.object(fix_router, "auto_fix_code") as provider:
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="Other"),
                authenticated_user="test-user",
            )

        provider.assert_not_called()
        self.assertEqual(result.fixed_code, source)
        self.assertEqual(result.proposal_status, "unsupported")
        self.assertEqual(result.validation["status"], "unsupported")

    def test_selected_language_mismatch_is_rejected_before_provider_or_analysis(self):
        source = "function ratio(value) { return value / 0; }"
        with (
            patch.object(fix_router, "firebase_available", return_value=False),
            patch.object(fix_router, "analyze_code") as analyze,
            patch.object(fix_router, "auto_fix_code") as provider,
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="python"),
                authenticated_user="test-user",
            )

        analyze.assert_not_called()
        provider.assert_not_called()
        self.assertEqual(result.fixed_code, source)
        self.assertEqual(result.proposal_status, "language_mismatch")
        self.assertEqual(result.validation["status"], "language_mismatch")

    def test_unavailable_static_validation_keeps_the_proposal_inconclusive(self):
        source = "value = 1\n"
        proposed = "value = 2\n"
        analysis = {"supported": False, "issues": []}
        proposal = {
            "fixed_code": proposed,
            "changes": [],
            "change_count": 1,
            "summary": "A proposal was generated.",
            "ai_available": True,
            "error": None,
            "proposal_status": "proposed",
        }
        with (
            patch.object(fix_router, "analyze_code", return_value=analysis),
            patch.object(fix_router, "auto_fix_code", return_value=proposal) as provider,
        ):
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="python"),
                authenticated_user="test-user",
            )

        provider.assert_called_once()
        self.assertEqual(result.fixed_code, proposed)
        self.assertEqual(result.proposal_status, "inconclusive")
        self.assertEqual(result.validation["status"], "unverified")

    def test_whitespace_only_input_does_not_call_ai(self):
        source = " \r\n\t"
        with patch.object(fix_router, "auto_fix_code") as provider:
            result = fix_router.fix_code_route(
                CodeFixRequest(code=source, language="python"),
                authenticated_user="test-user",
            )

        provider.assert_not_called()
        self.assertEqual(result.fixed_code, source)
        self.assertEqual(result.proposal_status, "unchanged")
        self.assertIn("No source code", result.summary)

    def test_modified_proposal_must_pass_static_reanalysis_before_acceptance(self):
        original = "def ratio(value):\n    return value / 0\n"
        proposed = "def ratio(value):\n    return 0\n"
        finding = {
            "title": "Possible division by zero",
            "severity": "warning",
            "category": "correctness",
            "description": "A literal zero is used as the divisor.",
            "source": "test",
            "line": 2,
        }
        with patch.object(fix_router, "analyze_code", side_effect=[
            {"supported": True, "has_syntax_error": False, "issues": [finding]},
            {"supported": True, "has_syntax_error": False, "issues": []},
        ]):
            result = fix_router.validate_modified_fix_route(
                CodeFixValidationRequest(
                    original_code=original,
                    proposed_code=proposed,
                    language="Python",
                ),
                authenticated_user="test-user",
            )

        self.assertEqual(result["proposal_status"], "verified")
        self.assertEqual(result["validation"]["status"], "passed")
        self.assertEqual(result["validation"]["resolved_findings"], 1)

    def test_modified_syntax_error_is_rejected_without_static_success_fallback(self):
        with patch.object(fix_router, "analyze_code") as analyze:
            result = fix_router.validate_modified_fix_route(
                CodeFixValidationRequest(
                    original_code="def run():\n    return 1\n",
                    proposed_code="def run(:\n    return 1\n",
                    language="python",
                ),
                authenticated_user="test-user",
            )

        analyze.assert_not_called()
        self.assertEqual(result["proposal_status"], "rejected")
        self.assertEqual(result["validation"]["status"], "failed")

    def test_modified_proposal_cannot_convert_a_mismatched_original_language(self):
        result = fix_router.validate_modified_fix_route(
            CodeFixValidationRequest(
                original_code="function ratio(value) { return value / 0; }",
                proposed_code="def ratio(value):\n    return value\n",
                language="python",
            ),
            authenticated_user="test-user",
        )

        self.assertEqual(result["proposal_status"], "language_mismatch")
        self.assertEqual(result["validation"]["status"], "language_mismatch")

    def test_unaccepted_zip_download_is_rejected_before_upload_processing(self):
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(fix_router.fix_upload_route(
                file=UploadFile(filename="project.zip", file=BytesIO(b"")),
                download="true",
                authenticated_user="test-user",
            ))

        self.assertEqual(raised.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
