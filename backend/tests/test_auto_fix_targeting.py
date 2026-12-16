import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services import auto_fix_service


class AutoFixTargetingTests(unittest.TestCase):
    def test_system_prompt_removes_unused_credentials_and_preserves_required_usage(self):
        prompt = auto_fix_service._build_system_prompt("Python", "Python")

        self.assertIn("unused", prompt)
        self.assertIn("remove the assignment instead of adding an unused", prompt)
        self.assertIn("preserve their real usage", prompt)
        self.assertIn("Do not add unused variables or imports", prompt)

    def test_validation_retry_feedback_is_sent_with_original_source(self):
        source = "def calculate(value):\n    return value\n"
        feedback = (
            "The previous proposal was rejected after static re-analysis found "
            "an unused variable."
        )
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": source,
                "changes": [],
                "summary": "No changes.",
            })))
        ])
        client = Mock()
        client.chat.completions.create.return_value = completion
        issue = {
            "title": "[W0612] unused-variable",
            "description": "Unused variable 'unused'",
            "severity": "warning",
            "category": "unused",
            "source": "pylint",
            "line": 2,
        }

        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_code(
                source,
                "python",
                [issue],
                validation_feedback=feedback,
                request_mode="validation_retry",
            )

        user_prompt = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertTrue(result["ai_available"])
        self.assertIn(feedback, user_prompt)
        self.assertIn("SOURCE CODE:\n" + source, user_prompt)

    def test_small_division_by_zero_finding_targets_its_complete_function(self):
        source = "def divide(value, divisor):\n    return value / divisor\n"
        issue = {
            "title": "Possible division by zero",
            "description": "The divisor can be zero.",
            "severity": "warning",
            "line": 2,
            "source": "pylint",
        }
        replacement = (
            "def divide(value, divisor):\n"
            "    if divisor == 0:\n"
            "        raise ValueError('divisor must not be zero')\n"
            "    return value / divisor\n"
        )

        with patch(
            "app.services.auto_fix_service.auto_fix_code",
            return_value={
                "fixed_code": replacement,
                "changes": [{"issue": issue["title"], "change": "Check divisor."}],
                "summary": "Guarded the divisor.",
                "ai_available": True,
            },
        ) as fix:
            result = auto_fix_service.auto_fix_finding(
                source, "python", issue, "src/math_ops.py", "finding-1"
            )

        self.assertEqual(fix.call_args.kwargs["code"], source)
        self.assertTrue(fix.call_args.kwargs["targeted_region"])
        self.assertEqual(fix.call_args.kwargs["issues"][0]["finding_id"], "finding-1")
        self.assertEqual(result["fixed_code"], replacement)
        self.assertEqual(result["original_region"], source)
        self.assertEqual(result["change_count"], 1)
        self.assertEqual(result["changes"][0]["line"], 2)

    def test_targeted_fix_preserves_mixed_original_line_endings_outside_changed_lines(self):
        source = (
            "def calculate():\r\n"
            "    value = 1\n"
            "    return value\r\n"
        )
        generated = (
            "def calculate():\n"
            "    value = 2\n"
            "    return value\n"
        )
        issue = {
            "title": "Update the value",
            "severity": "warning",
            "line": 2,
            "source": "pylint",
        }

        with patch(
            "app.services.auto_fix_service.auto_fix_code",
            return_value={
                "fixed_code": generated,
                "changes": [],
                "summary": "Updated the value.",
                "ai_available": True,
            },
        ):
            result = auto_fix_service.auto_fix_finding(
                source, "python", issue, "mixed.py", "mixed-line-ending"
            )

        self.assertEqual(
            result["fixed_code"],
            "def calculate():\r\n"
            "    value = 2\n"
            "    return value\r\n",
        )
        self.assertEqual(result["change_count"], 1)

    def test_large_source_extracts_only_the_function_near_beginning_or_end(self):
        beginning = "def beginning(value):\n    return value / 0\n"
        ending = "def ending(value):\n    return value / 0\n"
        source = beginning + ("# unrelated filler\n" * 1_000) + ending
        lines = source.splitlines()

        for title, target_line, expected_region in (
            ("beginning bug", 2, beginning),
            ("ending bug", len(lines), ending),
        ):
            issue = {
                "title": title,
                "severity": "error",
                "line": target_line,
                "source": "pylint",
            }
            with self.subTest(finding=title):
                with patch(
                    "app.services.auto_fix_service.auto_fix_code",
                    side_effect=lambda **kwargs: {
                        "fixed_code": kwargs["code"],
                        "changes": [],
                        "summary": "No generated changes.",
                        "ai_available": True,
                    },
                ) as fix:
                    result = auto_fix_service.auto_fix_finding(
                        source, "python", issue, "src/large.py", title
                    )

                self.assertGreater(len(source), auto_fix_service.MAX_CODE_CHARS)
                self.assertEqual(fix.call_args.kwargs["code"], expected_region)
                self.assertNotIn("# unrelated filler", fix.call_args.kwargs["code"])
                self.assertEqual(result["fixed_code"], source)
                self.assertEqual(result["change_count"], 0)
                self.assertEqual(result["changes"], [])
                self.assertEqual(result["patch_start_line"], target_line - 1)

    def test_oversized_function_reduces_to_complete_containing_statement(self):
        source = (
            "def large_function(value):\n"
            "    target = value / 0\n"
            + "".join(f"    value += {index}\n" for index in range(2_000))
            + "    return target\n"
        )
        issue_line = 2
        issue = {
            "title": "Possible division by zero",
            "severity": "error",
            "line": issue_line,
        }

        with patch(
            "app.services.auto_fix_service.auto_fix_code",
            side_effect=lambda **kwargs: {
                "fixed_code": kwargs["code"],
                "changes": [],
                "summary": "",
                "ai_available": True,
            },
        ) as fix:
            result = auto_fix_service.auto_fix_finding(
                source, "python", issue, "large.py", "large-finding"
            )

        submitted_region = fix.call_args.kwargs["code"]
        self.assertEqual(submitted_region, "    target = value / 0\n")
        self.assertLessEqual(len(submitted_region) + len(fix.call_args.kwargs["context"]), 14_000)
        self.assertEqual(result["fixed_code"], source)

    def test_multiple_independent_findings_send_only_the_selected_function(self):
        source = (
            "def first(value):\n    return value / 0\n\n"
            "def second(value):\n    return value / 0\n"
        )
        selected_issue = {
            "title": "Second division-by-zero finding",
            "severity": "error",
            "line": 5,
            "source": "pylint",
        }
        with patch(
            "app.services.auto_fix_service.auto_fix_code",
            side_effect=lambda **kwargs: {
                "fixed_code": kwargs["code"],
                "changes": [],
                "summary": "",
                "ai_available": True,
            },
        ) as fix:
            auto_fix_service.auto_fix_finding(
                source, "python", selected_issue, "two_findings.py", "second-finding"
            )

        self.assertEqual(
            fix.call_args.kwargs["code"],
            "def second(value):\n    return value / 0\n",
        )
        self.assertEqual(
            [issue["title"] for issue in fix.call_args.kwargs["issues"]],
            ["Second division-by-zero finding"],
        )

    def test_large_finding_without_location_returns_actionable_error(self):
        source = "value = 1\n" * 2_000
        with patch("app.services.auto_fix_service.auto_fix_code") as fix:
            result = auto_fix_service.auto_fix_finding(
                source,
                "python",
                {"title": "File-level concern", "severity": "warning", "line": 0},
                "large.py",
                "file-level",
            )

        self.assertFalse(result["ai_available"])
        self.assertIn("no usable source line", result["error"])
        fix.assert_not_called()

    def test_small_finding_without_location_preserves_the_original_source(self):
        source = "int calculate(void) { return 1; }\n"
        with patch("app.services.auto_fix_service.auto_fix_code") as fix:
            result = auto_fix_service.auto_fix_finding(
                source,
                "c",
                {"title": "File-level concern", "severity": "warning", "line": 0},
                "sample.c",
                "file-level",
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertIn("no usable source line", result["error"])
        fix.assert_not_called()


    def test_java_and_javascript_targeted_fixes_preserve_unrelated_code(self):
        examples = (
            (
                "java",
                "class Sample {\n  int broken(int value) {\n    int result = value / 0;\n    return result;\n  }\n  // keep this comment\n  int other() { return 1; }\n}\n",
                3,
                "int result = value / 0;",
                "int result = value;",
            ),
            (
                "javascript",
                "function broken(value) {\n  const result = value / 0;\n  return result;\n}\n// keep this comment\nfunction other() { return 1; }\n",
                2,
                "const result = value / 0;",
                "const result = value;",
            ),
        )
        for language, source, line, before, after in examples:
            with self.subTest(language=language):
                issue = {
                    "title": "Possible division by zero",
                    "line": line,
                    "severity": "warning",
                    "category": "correctness",
                    "source": "tree_sitter",
                }

                def fake_fix(**kwargs):
                    self.assertEqual(kwargs["code"].strip(), before)
                    return {
                        "fixed_code": after,
                        "changes": [],
                        "summary": "Untrusted model summary.",
                        "ai_available": True,
                    }

                with patch(
                    "app.services.auto_fix_service.auto_fix_code",
                    side_effect=fake_fix,
                ):
                    result = auto_fix_service.auto_fix_finding(
                        source, language, issue, f"Sample.{language}", "finding-1"
                    )

                self.assertTrue(result["ai_available"])
                self.assertEqual(result["fixed_code"].count(after), 1)
                self.assertIn("// keep this comment", result["fixed_code"])
                self.assertIn("other() { return 1; }", result["fixed_code"])
                self.assertEqual(result["fixed_code"].count("value / 0"), 0)

    def test_java_and_javascript_statement_replacements_validate_in_full_source(self):
        examples = (
            (
                "java",
                "class Sample {\n  int broken(int value) {\n    int result = value / 0;\n    return result;\n  }\n}\n",
                3,
                "int result = value;",
            ),
            (
                "javascript",
                "function broken(value) {\n  const result = value / 0;\n  return result;\n}\n",
                2,
                "const result = value;",
            ),
        )
        for language, source, line, replacement in examples:
            with self.subTest(language=language):
                completion = SimpleNamespace(choices=[
                    SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                        "corrected_code": replacement,
                        "changes": [],
                        "summary": "Unverified model text.",
                    })))
                ])
                client = Mock()
                client.chat.completions.create.return_value = completion
                with patch.object(auto_fix_service, "_get_client", return_value=client):
                    result = auto_fix_service.auto_fix_finding(
                        source,
                        language,
                        {
                            "title": "Possible division by zero",
                            "line": line,
                            "severity": "warning",
                            "category": "correctness",
                            "source": "tree_sitter",
                        },
                        f"Sample.{language}",
                        "finding-1",
                    )

                self.assertTrue(result["ai_available"])
                self.assertIn(replacement, result["fixed_code"])
                self.assertTrue(result["syntax_valid"])
                self.assertEqual(result["change_count"], 1)
                self.assertEqual(result["changes"][0]["line"], line)
                self.assertIn("value / 0", result["changes"][0]["original"])
                self.assertIn("value;", result["changes"][0]["fixed"])
                self.assertNotIn("Unverified model text", result["summary"])

    def test_cpp_targeted_loop_replacement_validates_after_full_source_splice(self):
        source = (
            "#include <vector>\n"
            "int sum(const std::vector<int>& values) {\n"
            "  int total = 0;\n"
            "  for (int i = 0; i <= values.size(); ++i) {\n"
            "    total += values[i];\n"
            "  }\n"
            "  return total;\n"
            "}\n"
            "int unrelated() { return 99; }\n"
        )
        replacement = (
            "for (int i = 0; i < values.size(); ++i) {\n"
            "    total += values[i];\n"
            "  }"
        )
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": replacement,
                "changes": [],
                "summary": "Unverified generated text.",
            })))
        ])
        client = Mock()
        client.chat.completions.create.return_value = completion
        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_finding(
                source,
                "cpp",
                {
                    "title": "Loop may access past the end of the vector",
                    "line": 4,
                    "severity": "warning",
                    "category": "correctness",
                    "source": "tree_sitter",
                },
                "sample.cpp",
                "cpp-loop",
            )

        self.assertTrue(result["ai_available"])
        self.assertTrue(result["syntax_valid"])
        self.assertIn("i < values.size()", result["fixed_code"])
        self.assertIn("total += values[i];", result["fixed_code"])
        self.assertIn("int unrelated() { return 99; }", result["fixed_code"])
        self.assertNotIn("i <= values.size()", result["fixed_code"])
        self.assertNotIn("Unverified generated text", result["summary"])

    def test_targeted_unused_python_import_can_be_removed_with_empty_replacement(self):
        source = 'import os\nprint("ready")\n'
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": "",
                "changes": [],
                "summary": "Removed the unused import.",
            })))
        ])
        client = Mock()
        client.chat.completions.create.return_value = completion

        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_finding(
                source,
                "python",
                {
                    "title": "[W0611] os",
                    "description": "Unused import os",
                    "recommendation": "Remove the unused import to keep the namespace clean.",
                    "severity": "warning",
                    "category": "unused",
                    "source": "pylint",
                    "line": 1,
                },
                "sample.py",
                "unused-os",
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], 'print("ready")\n')
        self.assertTrue(result["syntax_valid"])
        self.assertEqual(result["change_count"], 1)

    def test_empty_replacements_are_rejected_outside_unused_python_import_targeting(self):
        completion = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": "",
                "changes": [],
                "summary": "Removed code.",
            })))
        ])
        client = Mock()
        client.chat.completions.create.return_value = completion
        unused_import = {
            "title": "[W0611] os",
            "severity": "warning",
            "category": "unused",
            "rule_id": "W0611",
            "line": 1,
        }
        cases = (
            ("python", "import os\n", unused_import, False),
            ("python", "value = 1\n", unused_import, True),
            ("python", "import os\n", {"title": "Possible division by zero", "line": 1}, True),
            (
                "python",
                "import os\n",
                {
                    "title": "Possible division by zero",
                    "description": "There may be an unused import.",
                    "line": 1,
                },
                True,
            ),
            ("javascript", "import os\n", unused_import, True),
        )

        for language, source, issue, targeted_region in cases:
            with self.subTest(language=language, targeted_region=targeted_region, source=source):
                with patch.object(auto_fix_service, "_get_client", return_value=client):
                    result = auto_fix_service.auto_fix_code(
                        source,
                        language,
                        [issue],
                        targeted_region=targeted_region,
                    )

                self.assertFalse(result["ai_available"])
                self.assertEqual(result["fixed_code"], source)
                self.assertIn("empty corrected code", result["error"])

    def test_same_language_fixes_are_parser_validated_for_every_supported_language(self):
        examples = {
            "python": (
                "def ratio(value):\n    return value / 0\n",
                "def ratio(value):\n    return value\n",
                2,
            ),
            "javascript": (
                "function ratio(value) { return value / 0; }",
                "function ratio(value) { return value; }",
                1,
            ),
            "typescript": (
                "function ratio(value: number): number { return value / 0; }",
                "function ratio(value: number): number { return value; }",
                1,
            ),
            "java": (
                "class Ratio { int run(int value) { return value / 0; } }",
                "class Ratio { int run(int value) { return value; } }",
                1,
            ),
            "c": (
                "int ratio(int value) { return value / 0; }",
                "int ratio(int value) { return value; }",
                1,
            ),
            "cpp": (
                "int ratio(int value) { return value / 0; }",
                "int ratio(int value) { return value; }",
                1,
            ),
            "csharp": (
                "class Ratio { int Run(int value) { return value / 0; } }",
                "class Ratio { int Run(int value) { return value; } }",
                1,
            ),
            "go": (
                "package main\nfunc ratio(value int) int { return value / 0 }\n",
                "package main\nfunc ratio(value int) int { return value }\n",
                2,
            ),
            "rust": (
                "fn ratio(value: i32) -> i32 { value / 0 }",
                "fn ratio(value: i32) -> i32 { value }",
                1,
            ),
            "ruby": (
                "def ratio(value)\n  value / 0\nend\n",
                "def ratio(value)\n  value\nend\n",
                2,
            ),
            "php": (
                "<?php function ratio($value) { return $value / 0; }",
                "<?php function ratio($value) { return $value; }",
                1,
            ),
            "swift": (
                "func ratio(_ value: Int) -> Int { value / 0 }",
                "func ratio(_ value: Int) -> Int { value }",
                1,
            ),
            "kotlin": (
                "fun ratio(value: Int): Int { value / 0 }",
                "fun ratio(value: Int): Int { value }",
                1,
            ),
        }

        for language, (source, corrected, line) in examples.items():
            issue = {
                "title": "Possible division by zero",
                "severity": "warning",
                "category": "correctness",
                "line": line,
            }
            response = json.dumps({
                "corrected_code": corrected,
                "changes": [],
                "summary": "Corrected the divisor.",
            })
            with self.subTest(language=language):
                with (
                    patch.object(auto_fix_service, "_get_client", return_value=Mock()),
                    patch.object(
                        auto_fix_service,
                        "_request_with_gemini_fallback",
                        return_value=response,
                    ),
                ):
                    result = auto_fix_service.auto_fix_code(source, language, [issue])

                self.assertTrue(result["ai_available"])
                self.assertEqual(result["fixed_code"], corrected)
                self.assertEqual(result["target_language"], language)
                self.assertTrue(auto_fix_service.source_parser_status(language, corrected))


if __name__ == "__main__":
    unittest.main()
