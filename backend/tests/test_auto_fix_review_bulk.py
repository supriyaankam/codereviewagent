import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.routers import reviews as reviews_router
from app.analyzers.python_analyzer import run_pylint_analysis
from app.services import auto_fix_service


class ReviewBulkAutoFixTests(unittest.TestCase):
    @staticmethod
    def make_source():
        lines = ["// repeated filler"] * 76
        lines[0] = "#include <vector>"
        for line, text in {
            23: "int first(std::vector<int>& values) {",
            24: "  if (values[0] == 0) {",
            25: "    values[0] = 1;",
            26: "  }",
            27: "  return values.empty() ? 0 : values[0];",
            28: "}",
            43: "int second() {",
            44: "  return 1;",
            45: "}",
            50: "int third() {",
            51: "  int x = 1;",
            52: "  return x;",
            53: "}",
        }.items():
            lines[line - 1] = text
        return "\n".join(lines) + "\n"

    @staticmethod
    def findings():
        return [
            {"finding_id": "third", "line": 51, "severity": "warning", "title": "third"},
            {"finding_id": "first", "line": 24, "severity": "error", "title": "first"},
            {"finding_id": "second", "line": 44, "severity": "warning", "title": "second"},
        ]

    def test_bulk_review_route_applies_targeted_regions_and_allows_region_line_changes(self):
        source = self.make_source()
        proposals = [
            (
                "  if (!values.empty()) {\n"
                "    if (values[0] == 0) {\n"
                "      values[0] = 1;\n"
                "    }\n"
                "  }"
            ),
            "  return 2;",
            "  int x = 2;\n  x += 1;",
        ]
        client = Mock()
        client.chat.completions.create.side_effect = [
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": proposal,
                "changes": [],
                "summary": "Targeted correction.",
            })))])
            for proposal in proposals
        ]
        body = reviews_router.ReviewFixRequest(
            code=source,
            language="c++",
            source_language="c++",
            issues=self.findings(),
            filename="sample.cpp",
        )

        with (
            patch.object(auto_fix_service, "_get_client", return_value=client),
            patch.object(reviews_router, "analyze_code", return_value={
                "issues": [],
                "summary": {"counts": {"total": 0}},
                "supported": True,
                "has_syntax_error": False,
                "language": "c++",
            }),
        ):
            result = reviews_router.fix_review_route(body, _authenticated_user="test-user")

        self.assertTrue(result.ai_available)
        self.assertNotEqual(result.fixed_code, source)
        self.assertEqual(len(result.fixed_code.splitlines()), 79)
        self.assertEqual(client.chat.completions.create.call_count, 3)
        self.assertEqual(result.fixed_code.splitlines()[0], "#include <vector>")
        self.assertIn("return 2;", result.fixed_code)
        self.assertIn("x += 1;", result.fixed_code)

    def test_real_line_one_change_is_rejected_by_prefix_validation(self):
        source = self.make_source()
        proposed = source.replace("#include <vector>", "#include <string>", 1)

        with self.assertLogs(auto_fix_service.logger, level="WARNING") as captured:
            accepted = auto_fix_service._changes_confined_to_findings(
                source,
                proposed,
                "c++",
                self.findings(),
            )

        self.assertFalse(accepted)
        self.assertIn("reason=immutable_prefix_changed", "\n".join(captured.output))

    def test_repeated_lines_do_not_confuse_targeted_replacement_mapping(self):
        source = self.make_source()
        region = auto_fix_service._parser_finding_region(
            source, "c++", self.findings()[1]
        )
        self.assertEqual(region, (24, 26))
        lines = source.splitlines(keepends=True)
        offsets = auto_fix_service._line_offsets(source)
        start, end = offsets[region[0] - 1], offsets[region[1]]
        replacement = (
            "  if (!values.empty()) {\n"
            "    if (values[0] == 0) {\n"
            "      values[0] = 1;\n"
            "    }\n"
            "  }\n"
        )
        proposed = source[:start] + replacement + source[end:]
        valid, reason = auto_fix_service._validate_region_splices(
            source,
            proposed,
            [{"start": start, "end": end, "replacement": replacement}],
        )

        self.assertTrue(valid)
        self.assertEqual(reason, "authorized_splices_match")
        self.assertEqual(len(lines), 76)
        self.assertEqual(len(proposed.splitlines()), 78)

    def test_pylint_w0621_uses_python_ast_region_for_bulk_autofix(self):
        source = (
            "value = 1\n"
            "def outer():\n"
            "    def inner(value):\n"
            "        return value\n"
            "    return inner(value)\n"
        )
        issue = next(
            finding.to_dict()
            for finding in run_pylint_analysis(source)
            if finding.title == "[W0621] redefined-outer-name"
        )
        self.assertEqual((issue["line"], issue["column"]), (3, 14))

        replacement = "    def inner(local_value):\n        return local_value\n"
        with (
            patch.object(auto_fix_service, "extract_statement_region", return_value=None),
            patch.object(
                auto_fix_service,
                "auto_fix_code",
                return_value={
                    "fixed_code": replacement,
                    "changes": [],
                    "summary": "Renamed the shadowing parameter.",
                    "ai_available": True,
                },
            ) as fix,
        ):
            result = auto_fix_service.auto_fix_findings(source, "python", [issue])

        self.assertEqual(
            fix.call_args.kwargs["code"],
            "    def inner(value):\n        return value\n",
        )
        self.assertEqual(fix.call_args.kwargs["issues"][0]["line"], 1)
        self.assertEqual(fix.call_args.kwargs["issues"][0]["column"], 14)
        self.assertEqual(fix.call_args.kwargs["issues"][0]["source"], "pylint")
        self.assertTrue(result["ai_available"])
        self.assertEqual(
            result["fixed_code"],
            "value = 1\n"
            "def outer():\n"
            "    def inner(local_value):\n"
            "        return local_value\n"
            "    return inner(value)\n",
        )

    def test_splice_validation_rejects_unrelated_edit(self):
        source = self.make_source()
        start, end = 0, len("#include <vector>\n")
        replacement = "#include <string>\n"
        proposed = source[:start] + replacement + source[end:]
        unrelated = proposed.replace("// repeated filler", "// changed filler", 1)

        valid, reason = auto_fix_service._validate_region_splices(
            source,
            unrelated,
            [{"start": start, "end": end, "replacement": replacement}],
        )

        self.assertFalse(valid)
        self.assertEqual(reason, "source_outside_authorized_splices_changed")


if __name__ == "__main__":
    unittest.main()
