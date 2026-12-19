import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.run_benchmark import (
    MANIFEST_PATH,
    _load_benchmark_environment,
    calculate_metrics,
    finding_matches_expected,
    render_markdown,
    run_benchmark,
    validate_ai_line_references,
)


class BenchmarkMatchingTests(unittest.TestCase):
    def test_detection_requires_expected_category_and_bug_specific_terms(self):
        sample = {
            "expected_categories": ["security"],
            "match_terms": [["sql injection", "query injection"]],
        }

        self.assertTrue(finding_matches_expected({
            "category": "security",
            "title": "Potential SQL injection",
            "explanation": "User input is interpolated into the SQL query.",
        }, sample))
        self.assertFalse(finding_matches_expected({
            "category": "quality",
            "title": "Unused variable in query",
            "explanation": "The local value is never read.",
        }, sample))
        self.assertFalse(finding_matches_expected({
            "category": "security",
            "title": "Hardcoded credential",
            "explanation": "A password is embedded in the source.",
        }, sample))

    def test_line_audit_rejects_malformed_out_of_range_and_blank_citations(self):
        code = "first = 1\n\nlast = 3\n"
        accepted, rejected = validate_ai_line_references([
            {"line": 1},
            {"line": "2"},
            {"line": 0},
            {"line": 4},
            {"line": 2},
            {"line": True},
        ], code)

        self.assertEqual(accepted, [{"line": 1}])
        self.assertEqual(
            [entry["line_status"] for entry in rejected],
            ["invalid", "invalid", "out_of_range", "blank_line", "invalid"],
        )

    def test_metrics_use_bug_label_matches_and_clean_sample_alerts(self):
        samples = [
            {
                "id": "bug",
                "is_buggy": True,
                "expected_categories": ["correctness"],
                "match_terms": [["division by zero"]],
            },
            {
                "id": "clean-alert",
                "is_buggy": False,
                "expected_categories": [],
                "match_terms": [],
            },
            {
                "id": "clean",
                "is_buggy": False,
                "expected_categories": [],
                "match_terms": [],
            },
        ]
        predictions = {
            "bug": [{
                "category": "correctness",
                "title": "Division by zero",
                "description": "The divisor can be zero.",
            }],
            "clean-alert": [{"category": "quality", "title": "Unrelated warning"}],
            "clean": [],
        }

        metrics = calculate_metrics(samples, predictions)

        self.assertEqual(
            (metrics["tp"], metrics["fp"], metrics["tn"], metrics["fn"]),
            (1, 1, 1, 0),
        )
        self.assertEqual(metrics["detection_rate"], 1.0)
        self.assertEqual(metrics["false_positive_rate"], 0.5)


class BenchmarkRunnerTests(unittest.TestCase):
    def test_dotenv_loader_reads_provider_keys_without_exposing_values(self):
        test_keys = {
            "GROQ_API_KEY": "benchmark-test-groq-value",
            "GEMINI_API_KEY": "benchmark-test-gemini-value",
        }
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text(
                "\n".join(f"{key}={value}" for key, value in test_keys.items()),
                encoding="utf-8",
            )
            with patch.dict(os.environ):
                for key in test_keys:
                    os.environ.pop(key, None)

                _load_benchmark_environment(env_path)

                self.assertEqual(
                    {key: os.environ[key] for key in test_keys},
                    test_keys,
                )

    def test_ai_unavailability_is_recorded_and_not_counted_as_ai_detection(self):
        analyzer = Mock(return_value={"issues": []})
        reviewer = Mock(return_value={
            "issues": [],
            "static_issues": [],
            "ai_available": False,
            "fallback_reason": "No provider configured.",
            "failure_category": "not_configured",
        })

        test_keys = ("benchmark-test-groq-value", "benchmark-test-gemini-value")
        with patch.dict(os.environ, {
            "GROQ_API_KEY": test_keys[0],
            "GEMINI_API_KEY": test_keys[1],
        }):
            report = run_benchmark(
                manifest_path=MANIFEST_PATH,
                analyzer=analyzer,
                ai_reviewer=reviewer,
            )
        report_text = json.dumps(report)

        self.assertEqual(analyzer.call_count, 60)
        self.assertEqual(reviewer.call_count, 60)
        self.assertNotIn(test_keys[0], report_text)
        self.assertNotIn(test_keys[1], report_text)
        self.assertEqual(report["metrics"]["ai_availability"]["unavailable"], 60)
        line_audit = report["metrics"]["ai_line_reference_audit"]
        self.assertEqual(line_audit["denominator_ai_findings_returned"], 0)
        self.assertEqual(line_audit["status"], "not_measurable_no_ai_findings")
        self.assertIsNone(line_audit["valid_line_rate"])
        self.assertIn("not_measurable_no_ai_findings", render_markdown(report))
        self.assertEqual(
            report["benchmark"]["target_evaluation"]["ai_plus_static"]["status"],
            "inconclusive_ai_unavailable",
        )
        self.assertEqual(
            report["benchmark"]["target_evaluation"]["static_only"]["status"],
            "not_met",
        )
        self.assertEqual(report["metrics"]["ai_only_available_samples"]["bug_samples"], 0)
        self.assertIsNone(
            report["metrics"]["ai_only_available_samples"]["detection_rate"],
        )
        self.assertEqual(
            report["metrics"]["ai_plus_static"]["tp"],
            report["metrics"]["static_only"]["tp"],
        )


if __name__ == "__main__":
    unittest.main()
