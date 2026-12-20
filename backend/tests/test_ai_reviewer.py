import json
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from groq import (
    APIError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    RateLimitError,
)
from google.genai.errors import ClientError

from app.services.code_analyzer import analyze_code
from app.services.ai_reviewer import (
    _ALLOWED_SOURCES,
    _AI_REVIEW_RESPONSE_FORMAT,
    _SYSTEM_PROMPT,
    _InvalidAIResponse,
    _gemini_response_schema,
    _grounding_retry_guidance,
    _rate_limit_retry_seconds,
    _static_risk,
    _parse_response,
    run_ai_review,
    test_gemini_connection,
)


def _completion(content, finish_reason="stop", model="openai/gpt-oss-120b"):
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(
            finish_reason=finish_reason,
            message=SimpleNamespace(content=content),
        )],
    )


class AIReviewerResponseTests(unittest.TestCase):
    def setUp(self):
        self.valid_payload = {
            "overall_risk": "medium",
            "summary": "A maintainability issue was found.",
            "issues": [{
                "severity": "warning",
                "category": "quality",
                "title": "Repeated use of `value`",
                "explanation": "The `value` identifier is reused.",
                "recommendation": "Extract a helper.",
                "line": 4,
                "source": "ai",
                "confidence": "high",
                "beginner_explanation": {
                    "problem": "Logic repeats.",
                    "cause": "The operation is written twice.",
                    "impact": "Changes can become inconsistent.",
                    "fix": "Extract a helper.",
                    "example": "",
                    "concept": "Reuse",
                },
            }],
        }
        self.static_issue = {
            "title": "Static syntax finding",
            "severity": "critical",
            "category": "syntax",
            "description": "Syntax is invalid.",
            "recommendation": "Correct the syntax.",
            "line": 1,
            "source": "syntax",
        }

    def test_rate_limit_retry_delay_uses_reset_headers_when_retry_after_is_absent(self):
        self.assertEqual(
            _rate_limit_retry_seconds({
                "x-ratelimit-reset-requests": "28s",
                "x-ratelimit-reset-tokens": "1m2.5s",
            }),
            63,
        )

    def _run(self, responses, static_issues=None, code=None):
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(response) for response in responses
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code=code or "value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=static_issues or [],
            )
        return result, client

    def _parse(self, payload):
        return _parse_response(
            json.dumps(payload),
            [],
            "value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
            "python",
        )

    def _gemini_client(self, text):
        client = Mock()
        client.models.generate_content.return_value = SimpleNamespace(text=text)
        return client

    def _run_with_groq_error(self, error, gemini_client, static_issues=None, code=None):
        groq_client = Mock()
        groq_client.chat.completions.create.side_effect = error
        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq_client),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini_client),
        ):
            result = run_ai_review(
                code=code or "value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=static_issues or [],
            )
        return result, groq_client

    def test_groq_success_does_not_call_gemini(self):
        client = Mock()
        client.chat.completions.create.return_value = _completion(
            json.dumps(self.valid_payload)
        )
        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client") as get_gemini,
        ):
            result = run_ai_review(
                code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        client.chat.completions.create.assert_called_once()
        get_gemini.assert_not_called()

    def test_missing_groq_key_uses_configured_gemini_client_and_json_schema(self):
        gemini = self._gemini_client(json.dumps(self.valid_payload))
        with (
            patch("app.services.ai_reviewer._get_client", return_value=None),
            patch("app.services.ai_reviewer.genai.Client", return_value=gemini) as make_client,
            patch.dict("os.environ", {
                "GEMINI_API_KEY": "gemini-test-key",
                "GEMINI_REVIEW_MODEL": "gemini-test-model",
            }),
        ):
            result = run_ai_review(
                code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        make_client.assert_called_once_with(api_key="gemini-test-key")
        request = gemini.models.generate_content.call_args.kwargs
        self.assertEqual(request["model"], "gemini-test-model")
        self.assertIn("=== SOURCE CODE ===", request["contents"])
        self.assertEqual(request["config"]["system_instruction"], _SYSTEM_PROMPT)
        self.assertEqual(request["config"]["response_mime_type"], "application/json")
        gemini_schema = request["config"]["response_schema"]
        self.assertEqual(
            gemini_schema,
            _gemini_response_schema(
                _AI_REVIEW_RESPONSE_FORMAT["json_schema"]["schema"]
            ),
        )
        self.assertNotIn("additional_properties", json.dumps(gemini_schema))
        self.assertNotIn("additionalProperties", json.dumps(gemini_schema))

    def test_gemini_schema_conversion_preserves_required_types_arrays_and_enums(self):
        source_schema = _AI_REVIEW_RESPONSE_FORMAT["json_schema"]["schema"]
        gemini_schema = _gemini_response_schema(source_schema)

        self.assertEqual(gemini_schema["required"], source_schema["required"])
        self.assertEqual(gemini_schema["type"], "object")
        issue_schema = gemini_schema["properties"]["issues"]
        self.assertEqual(issue_schema["type"], "array")
        self.assertEqual(
            issue_schema["items"]["required"],
            source_schema["properties"]["issues"]["items"]["required"],
        )
        self.assertEqual(
            gemini_schema["properties"]["overall_risk"]["enum"],
            ["critical", "high", "medium", "low", "info"],
        )

        def all_keys(value):
            if isinstance(value, dict):
                for key, nested in value.items():
                    yield key
                    yield from all_keys(nested)
            elif isinstance(value, list):
                for nested in value:
                    yield from all_keys(nested)

        keys = set(all_keys(gemini_schema))
        self.assertNotIn("additionalProperties", keys)
        self.assertNotIn("additional_properties", keys)

    def test_groq_rate_limit_uses_gemini(self):
        body = {"error": {"message": "Rate limit reached for requests per minute (RPM)."}}
        response = httpx.Response(
            429,
            request=httpx.Request("POST", "https://api.groq.com"),
            json=body,
            headers={"retry-after": "5"},
        )
        error = RateLimitError("rate limited", response=response, body=body)
        gemini = self._gemini_client(json.dumps(self.valid_payload))

        result, groq = self._run_with_groq_error(error, gemini)

        self.assertTrue(result["ai_available"])
        gemini.models.generate_content.assert_called_once()
        groq.chat.completions.create.assert_called_once()

    def test_groq_authentication_failure_uses_gemini(self):
        response = httpx.Response(
            401, request=httpx.Request("POST", "https://api.groq.com")
        )
        error = AuthenticationError("unauthorized", response=response, body={})
        gemini = self._gemini_client(json.dumps(self.valid_payload))

        result, _ = self._run_with_groq_error(error, gemini)

        self.assertTrue(result["ai_available"])
        gemini.models.generate_content.assert_called_once()

    def test_groq_timeout_and_api_failures_use_gemini(self):
        request = httpx.Request("POST", "https://api.groq.com")
        for error in (
            APITimeoutError(request),
            APIError("connection failed", request, body=None),
        ):
            with self.subTest(error=type(error).__name__):
                gemini = self._gemini_client(json.dumps(self.valid_payload))
                result, _ = self._run_with_groq_error(error, gemini)

                self.assertTrue(result["ai_available"])
                gemini.models.generate_content.assert_called_once()

    def test_groq_bad_request_does_not_use_gemini(self):
        response = httpx.Response(
            400,
            request=httpx.Request("POST", "https://api.groq.com"),
            json={"error": {"message": "invalid request", "code": "invalid_parameter"}},
        )
        error = BadRequestError(
            "Bad Request",
            response=response,
            body={"error": {"message": "invalid request", "code": "invalid_parameter"}},
        )
        groq = Mock()
        groq.chat.completions.create.side_effect = error
        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq),
            patch("app.services.ai_reviewer._get_gemini_client") as get_gemini,
        ):
            result = run_ai_review(
                code="value = 1\n",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(result["failure_category"], "bad_request")
        get_gemini.assert_not_called()

    def test_gemini_failure_preserves_safe_static_fallback(self):
        request = httpx.Request("POST", "https://api.groq.com")
        groq_error = APIError("connection failed", request, body=None)
        groq = Mock()
        groq.chat.completions.create.side_effect = groq_error
        gemini = Mock()
        gemini.models.generate_content.side_effect = RuntimeError("provider failed")

        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
        ):
            result = run_ai_review(
                code="value = 1\n",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["static_issues"], [self.static_issue])

    def test_gemini_client_error_logs_safe_metadata_without_credentials(self):
        gemini_key = "gemini-diagnostic-key-sentinel"
        source_secret = "review-source-sentinel"
        code = f"value = '{source_secret}'\n"
        gemini = self._gemini_client("")
        gemini.models.generate_content.side_effect = ClientError(
            429,
            {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": (
                        f"Quota rejected {code} GEMINI_API_KEY={gemini_key}"
                    ),
                }
            },
        )

        with (
            patch("app.services.ai_reviewer._get_client", return_value=None),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_REVIEW_MODEL": "gemini-test-model"}),
            self.assertLogs("app.services.ai_reviewer", level="ERROR") as logs,
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        diagnostic = "\n".join(logs.output)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertIn("http_status=429", diagnostic)
        self.assertIn("provider_code=RESOURCE_EXHAUSTED", diagnostic)
        self.assertIn("provider_category=quota_or_rate_limit", diagnostic)
        self.assertIn("model=gemini-test-model", diagnostic)
        self.assertNotIn(gemini_key, diagnostic)
        self.assertNotIn(source_secret, diagnostic)
        self.assertNotIn(code, diagnostic)

    def test_gemini_truncated_response_falls_back_without_accepting_partial_review(self):
        gemini = Mock()
        gemini.models.generate_content.return_value = SimpleNamespace(
            text=json.dumps(self.valid_payload),
            candidates=[SimpleNamespace(finish_reason="MAX_TOKENS")],
        )

        with (
            patch("app.services.ai_reviewer._get_client", return_value=None),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
        ):
            result = run_ai_review(
                code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["failure_category"], "gemini_response_truncated")
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(gemini.models.generate_content.call_count, 2)

    def test_gemini_response_uses_existing_grounding_and_preserves_static_findings(self):
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Review of `value`",
            explanation="The assigned `value` is repeated.",
            line=1,
        )
        static_issue = {**self.static_issue, "title": "Keep this static finding"}
        request = httpx.Request("POST", "https://api.groq.com")
        gemini = self._gemini_client(json.dumps(payload))
        result, _ = self._run_with_groq_error(
            APIError("connection failed", request, body=None),
            gemini,
            static_issues=[static_issue],
            code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["title"], "Review of `value`")
        self.assertEqual(result["static_issues"], [static_issue])

        payload["issues"][0]["explanation"] = "The missing_helper() call is undefined."
        invalid_gemini = self._gemini_client(json.dumps(payload))
        invalid_gemini.models.generate_content.side_effect = [
            SimpleNamespace(text=json.dumps(payload)),
            SimpleNamespace(text=json.dumps(payload)),
        ]
        rejected, _ = self._run_with_groq_error(
            APIError("connection failed", request, body=None),
            invalid_gemini,
            static_issues=[static_issue],
            code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
        )
        self.assertFalse(rejected["ai_available"])
        self.assertEqual(rejected["failure_category"], "gemini_response_ungrounded")
        self.assertEqual(rejected["static_issues"], [static_issue])
        self.assertEqual(invalid_gemini.models.generate_content.call_count, 2)
        retry_prompt = invalid_gemini.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("could not be grounded", retry_prompt)

    def test_gemini_missing_or_malformed_response_falls_back_safely(self):
        request = httpx.Request("POST", "https://api.groq.com")
        for text in (None, "", "not JSON"):
            with self.subTest(text=text):
                gemini = self._gemini_client(text)
                result, _ = self._run_with_groq_error(
                    APIError("connection failed", request, body=None),
                    gemini,
                    static_issues=[self.static_issue],
                )

                self.assertFalse(result["ai_available"])
                self.assertEqual(result["issues"], [])
                self.assertEqual(result["static_issues"], [self.static_issue])
                self.assertEqual(gemini.models.generate_content.call_count, 2)

    def test_gemini_ungrounded_first_response_can_recover_on_bounded_retry(self):
        code = "value = 1\nsecond = 2\nthird = 3\ncall(value)\n"
        invalid = deepcopy(self.valid_payload)
        invalid["issues"][0].update(
            title="Review of `missing_helper`",
            explanation="The missing_helper() function is undefined.",
            line=4,
        )
        corrected = deepcopy(self.valid_payload)
        corrected["issues"][0].update(
            title="Review of `value`",
            explanation="The `value` variable is passed to call().",
            line=4,
        )
        gemini = self._gemini_client("")
        gemini.models.generate_content.side_effect = [
            SimpleNamespace(text=json.dumps(invalid)),
            SimpleNamespace(text=json.dumps(corrected)),
        ]
        request = httpx.Request("POST", "https://api.groq.com")
        with (
            patch("app.services.ai_reviewer._get_client", return_value=None),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["title"], "Review of `value`")
        self.assertEqual(gemini.models.generate_content.call_count, 2)
        retry_prompt = gemini.models.generate_content.call_args_list[1].kwargs["contents"]
        self.assertIn("could not be grounded", retry_prompt)

    def test_gemini_connection_test_checks_key_model_and_structured_response(self):
        gemini = self._gemini_client('{"status":"ok"}')
        with (
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_REVIEW_MODEL": "gemini-test-model"}),
        ):
            result = test_gemini_connection()

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["model"], "gemini-test-model")
        request = gemini.models.generate_content.call_args.kwargs
        self.assertEqual(request["model"], "gemini-test-model")
        self.assertEqual(request["config"]["response_mime_type"], "application/json")
        self.assertEqual(request["config"]["http_options"]["timeout"], 30_000)

    def test_gemini_connection_test_reports_missing_key_without_request(self):
        with patch("app.services.ai_reviewer._get_gemini_client", return_value=None):
            result = test_gemini_connection()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["failure_category"], "not_configured")

    def test_provider_logs_redact_keys_and_submitted_credentials(self):
        groq_key = "groq-test-secret"
        gemini_key = "gemini-test-secret"
        code_secret = "submitted-source-secret"
        request = httpx.Request("POST", "https://api.groq.com")
        groq = Mock()
        groq.chat.completions.create.side_effect = APIError(
            f"failed with {groq_key} {code_secret}", request, body=None
        )
        gemini = Mock()
        gemini.models.generate_content.side_effect = RuntimeError(
            f"failed with {gemini_key} {code_secret}"
        )
        code = f"GEMINI_API_KEY = '{code_secret}'\n"

        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
            patch.dict("os.environ", {
                "GROQ_API_KEY": groq_key,
                "GEMINI_API_KEY": gemini_key,
            }),
            self.assertLogs("app.services.ai_reviewer", level="INFO") as logs,
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        diagnostic_log = "\n".join(logs.output)
        self.assertFalse(result["ai_available"])
        self.assertNotIn(groq_key, diagnostic_log)
        self.assertNotIn(gemini_key, diagnostic_log)
        self.assertNotIn(code_secret, diagnostic_log)
        submitted_prompt = gemini.models.generate_content.call_args.kwargs["contents"]
        self.assertNotIn(code_secret, submitted_prompt)

    def test_valid_json_is_accepted_and_requests_strict_json_schema(self):
        result, client = self._run([json.dumps(self.valid_payload)])

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["summary"], self.valid_payload["summary"])
        self.assertEqual(result["issues"][0]["title"], "Repeated use of `value`")
        request = client.chat.completions.create.call_args.kwargs
        response_format = request["response_format"]
        self.assertEqual(request["model"], "openai/gpt-oss-120b")
        self.assertEqual(
            [message["role"] for message in request["messages"]],
            ["system", "user"],
        )
        self.assertEqual(request["temperature"], 0.2)
        self.assertEqual(request["max_tokens"], 4096)
        self.assertEqual(response_format, _AI_REVIEW_RESPONSE_FORMAT)
        self.assertEqual(response_format["type"], "json_schema")
        self.assertTrue(response_format["json_schema"]["strict"])
        schema = response_format["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["overall_risk", "summary", "issues"])
        self.assertFalse(schema["additionalProperties"])
        issue_schema = schema["properties"]["issues"]["items"]
        self.assertEqual(
            issue_schema["required"],
            ["severity", "category", "title", "explanation", "recommendation", "line", "source", "confidence", "beginner_explanation"],
        )
        self.assertFalse(issue_schema["additionalProperties"])
        beginner_schema = issue_schema["properties"]["beginner_explanation"]
        self.assertEqual(
            beginner_schema["required"],
            ["problem", "cause", "impact", "fix", "example", "concept"],
        )
        self.assertFalse(beginner_schema["additionalProperties"])
        client.chat.completions.create.assert_called_once()

    def test_markdown_wrapped_json_is_accepted(self):
        response = f"Here is the review:\n```json\n{json.dumps(self.valid_payload)}\n```\nEnd."
        result, client = self._run([response])

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["line"], 4)
        client.chat.completions.create.assert_called_once()

    def test_schema_invalid_responses_retry_then_fall_back(self):
        invalid_payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "line": "four",
            }],
        }
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(invalid_payload)),
        ]
        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch(
                "app.services.ai_reviewer._get_gemini_client",
                return_value=None,
            ),
        ):
            with self.assertLogs("app.services.ai_reviewer", level="WARNING") as logs:
                result = run_ai_review(
                    code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                    language="python",
                    project_name="test-project",
                    static_issues=[],
                )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["failure_category"], "response_schema")
        self.assertIn("invalid response after retry", result["fallback_reason"])
        self.assertEqual(client.chat.completions.create.call_count, 2)
        diagnostic_log = "\n".join(logs.output)
        self.assertIn("reason=schema", diagnostic_log)
        self.assertIn("field=issues[0].line", diagnostic_log)
        self.assertIn("detail=type_or_range", diagnostic_log)
        self.assertIn("finish_reason=stop", diagnostic_log)

    def test_json_surrounded_by_explanatory_text_is_accepted(self):
        response = f"Review result:\n{json.dumps(self.valid_payload)}\nEnd of response."
        result, client = self._run([response])

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["title"], "Repeated use of `value`")
        client.chat.completions.create.assert_called_once()

    def test_malformed_response_retries_then_accepts_valid_json(self):
        result, client = self._run([
            "This is not JSON.",
            json.dumps(self.valid_payload),
        ])

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["title"], "Repeated use of `value`")
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_malformed_responses_fall_back_only_to_static_findings(self):
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion("not JSON <sensitive-response-fragment>"),
            _completion("still not JSON"),
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            with self.assertLogs("app.services.ai_reviewer", level="INFO") as logs:
                result = run_ai_review(
                    code="bad(",
                    language="python",
                    project_name="test-project",
                    static_issues=[self.static_issue],
                )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(len(result["static_issues"]), 1)
        self.assertEqual(result["static_issues"][0]["title"], "Static syntax finding")
        self.assertEqual(result["failure_category"], "response_json")
        self.assertIn("invalid response after retry", result["fallback_reason"])
        self.assertEqual(client.chat.completions.create.call_count, 2)
        diagnostic_log = "\n".join(logs.output)
        self.assertIn("model=openai/gpt-oss-120b", diagnostic_log)
        self.assertIn("response_model=openai/gpt-oss-120b", diagnostic_log)
        self.assertIn("finish_reason=stop", diagnostic_log)
        self.assertIn("content_type=str", diagnostic_log)
        self.assertIn("attempt=1", diagnostic_log)
        self.assertIn("attempt=2", diagnostic_log)
        self.assertNotIn("<sensitive-response-fragment>", diagnostic_log)

    def test_empty_responses_retry_then_fall_back_to_static_findings(self):
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(None),
            _completion(""),
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code="bad(",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(len(result["static_issues"]), 1)
        self.assertIn("empty response", result["fallback_reason"])
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_ai_findings_matching_static_findings_are_not_duplicated(self):
        matching_payload = {
            "overall_risk": "critical",
            "summary": "A syntax error was found.",
            "issues": [{
                "severity": "critical",
                "category": "syntax",
                "title": self.static_issue["title"],
                "explanation": self.static_issue["description"],
                "recommendation": self.static_issue["recommendation"],
                "line": self.static_issue["line"],
                "source": "ai",
                "confidence": "high",
                "beginner_explanation": deepcopy(
                    self.valid_payload["issues"][0]["beginner_explanation"]
                ),
            }],
        }
        client = Mock()
        client.chat.completions.create.return_value = _completion(json.dumps(matching_payload))
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code="bad(",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(result["overall_risk"], "critical")

    def test_invalid_issue_schema_is_rejected_not_coerced(self):
        invalid_payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "line": "four",
            }],
        }
        result, client = self._run([
            json.dumps(invalid_payload),
            json.dumps(self.valid_payload),
        ])

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["line"], 4)
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_explicit_enum_aliases_and_case_whitespace_are_normalized(self):
        payload = deepcopy(self.valid_payload)
        payload["overall_risk"] = " MEDIUM "
        issue = payload["issues"][0]
        issue["severity"] = " HIGH "
        issue["category"] = " ERROR-HANDLING "
        issue["source"] = " TEAM_STANDARD "
        issue["confidence"] = " HIGH "
        issue.pop("explanation")
        issue["description"] = "The same operation is repeated."
        issue.pop("recommendation")
        issue["suggested_fix"] = "Extract a helper."

        result = self._parse(payload)

        self.assertEqual(result["issues"][0]["severity"], "error")
        self.assertEqual(result["issues"][0]["category"], "quality")
        self.assertEqual(result["issues"][0]["source"], "ai")
        self.assertEqual(result["issues"][0]["confidence"], "high")
        self.assertEqual(
            result["issues"][0]["explanation"],
            "The same operation is repeated.",
        )
        self.assertEqual(result["issues"][0]["recommendation"], "Extract a helper.")
        self.assertEqual(result["issues"][0]["beginner_explanation"], {
            "problem": "Logic repeats.",
            "cause": "The operation is written twice.",
            "impact": "Changes can become inconsistent.",
            "fix": "Extract a helper.",
            "example": "",
            "concept": "Reuse",
        })

    def test_severity_aliases_preserve_low_findings_as_actionable(self):
        cases = (
            (" HIGH ", "error", "high"),
            (" MEDIUM ", "warning", "medium"),
            (" LOW ", "warning", "medium"),
            (" INFO ", "info", "info"),
        )
        for value, expected_severity, expected_risk in cases:
            with self.subTest(value=value):
                payload = deepcopy(self.valid_payload)
                payload["issues"][0]["severity"] = value
                result = self._parse(payload)
                self.assertEqual(result["issues"][0]["severity"], expected_severity)
                self.assertEqual(result["overall_risk"], expected_risk)

    def test_team_standard_categories_map_to_quality(self):
        for category in ("general", "error-handling", "architecture", "performance"):
            with self.subTest(category=category):
                payload = deepcopy(self.valid_payload)
                payload["issues"][0]["category"] = category
                result = self._parse(payload)
                self.assertEqual(result["issues"][0]["category"], "quality")

    def test_prompt_and_validator_share_all_source_values(self):
        source_schema = _SYSTEM_PROMPT.split('"source":', 1)[1].splitlines()[0]
        for source in _ALLOWED_SOURCES:
            with self.subTest(source=source):
                self.assertIn(source, source_schema)
                payload = deepcopy(self.valid_payload)
                payload["issues"][0]["source"] = source
                self._parse(payload)

    def test_missing_and_null_beginner_explanation_are_rejected(self):
        for beginner in ("missing", None):
            with self.subTest(beginner=beginner):
                payload = deepcopy(self.valid_payload)
                if beginner == "missing":
                    payload["issues"][0].pop("beginner_explanation")
                else:
                    payload["issues"][0]["beginner_explanation"] = beginner
                with self.assertRaises(_InvalidAIResponse) as caught:
                    self._parse(payload)
                self.assertEqual(caught.exception.reason, "schema")
                self.assertEqual(caught.exception.field, "issues[0].beginner_explanation")

    def test_invalid_beginner_explanation_shapes_are_rejected(self):
        cases = (
            (["not", "an", "object"], "issues[0].beginner_explanation", "type"),
            (
                {
                    **{key: "" for key in ("problem", "cause", "impact", "fix", "example", "concept")},
                    "problem": None,
                },
                "issues[0].beginner_explanation.problem",
                "type",
            ),
            (
                {
                    **{key: "" for key in ("problem", "cause", "impact", "fix", "example", "concept")},
                    "concept": 42,
                },
                "issues[0].beginner_explanation.concept",
                "type",
            ),
        )
        for beginner, field, detail in cases:
            with self.subTest(beginner=beginner):
                payload = deepcopy(self.valid_payload)
                payload["issues"][0]["beginner_explanation"] = beginner
                with self.assertRaises(_InvalidAIResponse) as raised:
                    self._parse(payload)
                self.assertEqual(raised.exception.reason, "schema")
                self.assertEqual(raised.exception.field, field)
                self.assertEqual(raised.exception.detail, detail)

    def test_schema_errors_identify_field_and_reason_without_coercion(self):
        cases = (
            ("overall_risk", lambda p: p.update(overall_risk=1), "overall_risk", "type"),
            (
                "overall risk unsupported value",
                lambda p: p.update(overall_risk="urgent"),
                "overall_risk",
                "unsupported_value",
            ),
            ("summary type", lambda p: p.update(summary=1), "summary", "type"),
            ("summary empty", lambda p: p.update(summary="  "), "summary", "empty"),
            ("issues type", lambda p: p.update(issues={}), "issues", "type"),
            (
                "issue type",
                lambda p: p.update(issues=["bad issue"]),
                "issues[0]",
                "type",
            ),
            (
                "severity",
                lambda p: p["issues"][0].update(severity="urgent"),
                "issues[0].severity",
                "unsupported_value",
            ),
            (
                "category",
                lambda p: p["issues"][0].update(category="unapproved"),
                "issues[0].category",
                "unsupported_value",
            ),
            (
                "line",
                lambda p: p["issues"][0].update(line="4"),
                "issues[0].line",
                "type_or_range",
            ),
            (
                "source",
                lambda p: p["issues"][0].update(source="unapproved"),
                "issues[0].source",
                "unsupported_value",
            ),
            (
                "confidence",
                lambda p: p["issues"][0].update(confidence="certain"),
                "issues[0].confidence",
                "unsupported_value",
            ),
            (
                "title missing",
                lambda p: p["issues"][0].pop("title"),
                "issues[0].title",
                "missing",
            ),
            (
                "title type",
                lambda p: p["issues"][0].update(title=3),
                "issues[0].title",
                "type",
            ),
            (
                "explanation missing",
                lambda p: p["issues"][0].pop("explanation"),
                "issues[0].explanation",
                "missing",
            ),
            (
                "explanation empty",
                lambda p: p["issues"][0].update(explanation=" "),
                "issues[0].explanation",
                "empty",
            ),
            (
                "recommendation missing",
                lambda p: p["issues"][0].pop("recommendation"),
                "issues[0].recommendation",
                "missing",
            ),
        )
        for name, mutate, field, detail in cases:
            with self.subTest(name=name):
                payload = deepcopy(self.valid_payload)
                mutate(payload)
                with self.assertRaises(_InvalidAIResponse) as raised:
                    self._parse(payload)
                self.assertEqual(raised.exception.reason, "schema")
                self.assertEqual(raised.exception.field, field)
                self.assertEqual(raised.exception.detail, detail)

    def test_unexpected_fields_are_rejected_at_each_response_level(self):
        cases = (
            ("response", lambda payload: payload.update(unexpected=True)),
            (
                "issue",
                lambda payload: payload["issues"][0].update(unexpected=True),
            ),
            (
                "beginner explanation",
                lambda payload: payload["issues"][0]["beginner_explanation"].update(
                    unexpected=True
                ),
            ),
        )
        for label, add_unexpected_field in cases:
            with self.subTest(level=label):
                payload = deepcopy(self.valid_payload)
                add_unexpected_field(payload)
                with self.assertRaises(_InvalidAIResponse) as raised:
                    self._parse(payload)
                self.assertEqual(raised.exception.reason, "schema")
                self.assertEqual(raised.exception.detail, "unexpected")

    def test_aliases_do_not_make_explanation_or_recommendation_optional(self):
        for field, alias, value in (
            ("explanation", "description", "An explanation."),
            ("recommendation", "fix", "A fix."),
        ):
            with self.subTest(field=field):
                payload = deepcopy(self.valid_payload)
                payload["issues"][0].pop(field)
                payload["issues"][0][alias] = value
                parsed = self._parse(payload)
                self.assertEqual(parsed["issues"][0][field], value)

                payload["issues"][0].pop(alias)
                with self.assertRaises(_InvalidAIResponse) as raised:
                    self._parse(payload)
                self.assertEqual(raised.exception.field, f"issues[0].{field}")
                self.assertEqual(raised.exception.detail, "missing")

    def test_invalid_canonical_text_field_does_not_fall_back_to_alias(self):
        payload = deepcopy(self.valid_payload)
        payload["issues"][0]["explanation"] = None
        payload["issues"][0]["description"] = "A valid alias."
        with self.assertRaises(_InvalidAIResponse) as raised:
            self._parse(payload)
        self.assertEqual(raised.exception.field, "issues[0].explanation")
        self.assertEqual(raised.exception.detail, "type")

    def test_invalid_overall_risk_retries_with_allowed_values_and_accepts_valid_response(self):
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["overall_risk"] = "urgent"
        result, client = self._run([
            json.dumps(invalid_payload),
            json.dumps(self.valid_payload),
        ])

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["overall_risk"], "medium")
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs[
            "messages"
        ][1]["content"]
        self.assertIn(
            "overall_risk` field MUST be exactly one of: critical, high, medium, low, info",
            retry_prompt,
        )

    def test_invalid_explanation_and_recommendation_alias_types_are_rejected(self):
        cases = (
            ("explanation", "description", None),
            ("explanation", "description", []),
            ("recommendation", "suggested_fix", None),
            ("recommendation", "fix", {}),
        )
        for field, alias, value in cases:
            with self.subTest(field=field, alias=alias, value=value):
                payload = deepcopy(self.valid_payload)
                payload["issues"][0].pop(field)
                payload["issues"][0][alias] = value
                with self.assertRaises(_InvalidAIResponse) as raised:
                    self._parse(payload)
                self.assertEqual(raised.exception.reason, "schema")
                self.assertEqual(raised.exception.field, f"issues[0].{field}")
                self.assertEqual(raised.exception.detail, "type")

    def test_schema_diagnostics_do_not_log_response_source_or_drop_static_findings(self):
        response_sentinel = "response_value_must_not_be_logged"
        source_sentinel = "source_code_must_not_be_logged"
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["issues"][0]["line"] = response_sentinel
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(invalid_payload)),
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            with self.assertLogs("app.services.ai_reviewer", level="WARNING") as logs:
                result = run_ai_review(
                    code=f"{source_sentinel} = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                    language="python",
                    project_name="test-project",
                    static_issues=[self.static_issue],
                )

        diagnostic_log = "\n".join(logs.output)
        self.assertIn("field=issues[0].line", diagnostic_log)
        self.assertIn("detail=type_or_range", diagnostic_log)
        self.assertNotIn(response_sentinel, diagnostic_log)
        self.assertNotIn(source_sentinel, diagnostic_log)
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(result["failure_category"], "response_schema")
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        self.assertIn("issues[0].line", retry_prompt)
        self.assertNotIn(response_sentinel, retry_prompt)

    def test_rate_limit_logs_safe_provider_details_and_selected_headers(self):
        source_sentinel = "source_code_must_not_be_logged"
        credential_sentinel = "api_key_must_not_be_logged"
        response_sentinel = "full_response_must_not_be_logged"
        cases = (
            (
                "requests per minute (RPM)",
                "RPM",
                "rate_limit_exceeded",
                "code:rate_limit_exceeded",
            ),
            (
                "requests per day (RPD)",
                "RPD",
                credential_sentinel,
                "message:rate limit (RPD)",
            ),
            ("tokens per minute (TPM)", "TPM", None, "message:rate limit (TPM)"),
            ("tokens per day (TPD)", "TPD", None, "message:rate limit (TPD)"),
        )

        for phrase, quota, code, expected_provider_error in cases:
            with self.subTest(quota=quota):
                body = {
                    "error": {
                        "message": (
                            f"Rate limit reached for {phrase}. "
                            f"{source_sentinel} {credential_sentinel} {response_sentinel}"
                        ),
                    },
                }
                if code:
                    body["error"]["code"] = code
                headers = {
                    "retry-after": "30",
                    "x-ratelimit-remaining-requests": "0",
                    "x-ratelimit-remaining-tokens": "1234",
                    "x-ratelimit-reset-requests": "28s",
                    "x-ratelimit-reset-tokens": "1m2.5s",
                    "x-ratelimit-remaining": "0",
                    "x-ratelimit-reset": credential_sentinel,
                    "authorization": credential_sentinel,
                }
                response = httpx.Response(
                    429,
                    headers=headers,
                    request=httpx.Request("POST", "https://api.groq.com"),
                    json=body,
                )
                error = RateLimitError(
                    "rate limited",
                    response=response,
                    body=body,
                )
                client = Mock()
                client.chat.completions.create.side_effect = error
                with (
                    patch("app.services.ai_reviewer._get_client", return_value=client),
                    patch(
                        "app.services.ai_reviewer._get_gemini_client",
                        return_value=None,
                    ),
                ):
                    with self.assertLogs("app.services.ai_reviewer", level="ERROR") as logs:
                        result = run_ai_review(
                            code=f"{source_sentinel} = 1",
                            language="python",
                            project_name="test-project",
                            static_issues=[],
                        )

                diagnostic_log = "\n".join(logs.output)
                self.assertIn("status=429", diagnostic_log)
                self.assertIn(f"quota={quota}", diagnostic_log)
                self.assertIn("retry-after': '30'", diagnostic_log)
                self.assertIn("x-ratelimit-remaining-requests': '0'", diagnostic_log)
                self.assertIn("x-ratelimit-remaining-tokens': '1234'", diagnostic_log)
                self.assertIn("x-ratelimit-reset-requests': '28s'", diagnostic_log)
                self.assertIn("x-ratelimit-reset-tokens': '1m2.5s'", diagnostic_log)
                self.assertIn(
                    f"provider_error={expected_provider_error}",
                    diagnostic_log,
                )
                self.assertNotIn(source_sentinel, diagnostic_log)
                self.assertNotIn(credential_sentinel, diagnostic_log)
                self.assertNotIn(response_sentinel, diagnostic_log)
                self.assertNotIn("authorization", diagnostic_log)
                self.assertFalse(result["ai_available"])
                self.assertEqual(result["failure_category"], "rate_limited")
                self.assertIn("Retry after approximately 30 seconds", result["fallback_reason"])
                self.assertIsNotNone(result["retry_after_at"])
                self.assertGreater(
                    datetime.fromisoformat(result["retry_after_at"]),
                    datetime.now(timezone.utc),
                )
                client.chat.completions.create.assert_called_once()

    def test_bad_request_logs_sanitized_provider_error_and_preserves_static_findings(self):
        source_sentinel = "int local_secret = 17;"
        api_key_sentinel = "gsk_test_credential_value"
        response_sentinel = "sensitive_response_content"
        provider_message = (
            "Unsupported request parameter `response_format`. "
            f"{source_sentinel} GROQ_API_KEY={api_key_sentinel} "
            f"Bearer {api_key_sentinel} "
            f'"content":"{response_sentinel}"'
        )
        body = {
            "error": {
                "message": provider_message,
                "type": "invalid_request_error",
                "code": "invalid_parameter",
                "param": "response_format",
            },
        }
        response = httpx.Response(
            400,
            request=httpx.Request("POST", "https://api.groq.com"),
            json=body,
        )
        error = BadRequestError(
            "Bad Request",
            response=response,
            body=body,
        )
        client = Mock()
        client.chat.completions.create.side_effect = error
        code = f"{source_sentinel}\n"

        with patch("app.services.ai_reviewer._get_client", return_value=client):
            with self.assertLogs("app.services.ai_reviewer", level="ERROR") as logs:
                result = run_ai_review(
                    code=code,
                    language="cpp",
                    project_name="test-project",
                    static_issues=[self.static_issue],
                )

        diagnostic_log = "\n".join(logs.output)
        self.assertIn("status=400", diagnostic_log)
        self.assertIn("error_type=BadRequestError", diagnostic_log)
        self.assertIn("provider_code=invalid_parameter", diagnostic_log)
        self.assertIn("parameter=response_format", diagnostic_log)
        self.assertIn("Unsupported request parameter", diagnostic_log)
        self.assertNotIn(source_sentinel, diagnostic_log)
        self.assertNotIn(api_key_sentinel, diagnostic_log)
        self.assertNotIn(response_sentinel, diagnostic_log)
        self.assertNotIn("GROQ_API_KEY", diagnostic_log)
        self.assertNotIn("Bearer", diagnostic_log)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["failure_category"], "bad_request")
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(result["issues"], [])
        self.assertIn("HTTP 400", result["fallback_reason"])

    def test_daily_groq_quotas_preserve_static_findings_without_calling_gemini(self):
        for quota, message, code in (
            ("RPD", "requests per day (RPD)", "rate_limit_rpd"),
            ("TPD", "tokens per day (TPD)", "rate_limit_tpd"),
        ):
            with self.subTest(quota=quota):
                body = {"error": {"message": f"Rate limit reached for {message}.", "code": code}}
                response = httpx.Response(
                    429,
                    request=httpx.Request("POST", "https://api.groq.com"),
                    headers={"retry-after": "86400"},
                    json=body,
                )
                error = RateLimitError("rate limited", response=response, body=body)
                gemini = self._gemini_client(json.dumps(self.valid_payload))

                result, groq = self._run_with_groq_error(
                    error,
                    gemini,
                    static_issues=[self.static_issue],
                )

                self.assertFalse(result["ai_available"])
                self.assertEqual(result["static_issues"], [self.static_issue])
                self.assertEqual(result["failure_category"], "rate_limited")
                self.assertIsNotNone(result["retry_after_at"])
                self.assertEqual(groq.chat.completions.create.call_count, 1)
                gemini.models.generate_content.assert_not_called()

    def test_gemini_http_503_preserves_static_findings_and_sanitizes_error(self):
        gemini = self._gemini_client("")
        gemini.models.generate_content.side_effect = ClientError(
            503,
            {"error": {"code": 503, "status": "UNAVAILABLE", "message": "service unavailable"}},
        )
        groq_error = APIError(
            "service unavailable",
            httpx.Request("POST", "https://api.groq.com"),
            body=None,
        )

        with (
            patch("app.services.ai_reviewer._get_client") as get_groq,
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
            self.assertLogs("app.services.ai_reviewer", level="ERROR") as logs,
        ):
            get_groq.return_value.chat.completions.create.side_effect = groq_error
            result = run_ai_review(
                code="value = 1\n",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        diagnostic = "\n".join(logs.output)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(result["failure_category"], "gemini_service_unavailable")
        self.assertIn("http_status=503", diagnostic)
        self.assertIn("provider_category=service_unavailable", diagnostic)
        gemini.models.generate_content.assert_called_once()

    def test_static_risk_normalizes_all_severity_aliases(self):
        cases = (
            ("critical", "critical"),
            ("error", "high"),
            ("high", "high"),
            ("warning", "medium"),
            ("medium", "medium"),
            ("info", "info"),
            ("low", "info"),
        )
        for severity, expected in cases:
            with self.subTest(severity=severity):
                self.assertEqual(
                    _static_risk([{"severity": severity}]),
                    expected,
                )
        self.assertEqual(
            _static_risk([{"severity": "low"}, {"severity": "high"}]),
            "high",
        )

    def test_json_validate_failed_retries_with_required_fields_then_preserves_static_findings(self):
        body = {
            "error": {
                "message": (
                    "Generated JSON does not match the expected schema. "
                    "/issues/3 is missing required properties: recommendation, line, "
                    "source, confidence, beginner_explanation."
                ),
                "type": "invalid_request_error",
                "code": "json_validate_failed",
                "param": "response_format",
                "failed_generation": '{"private_response":"must_not_be_logged"}',
            },
        }
        response = httpx.Response(
            400,
            request=httpx.Request("POST", "https://api.groq.com"),
            json=body,
        )
        error = BadRequestError("Bad Request", response=response, body=body)
        client = Mock()
        client.chat.completions.create.side_effect = [error, error]

        with patch("app.services.ai_reviewer._get_client", return_value=client):
            with self.assertLogs("app.services.ai_reviewer", level="WARNING") as logs:
                result = run_ai_review(
                    code="def private_function():\n    return 1\n",
                    language="python",
                    project_name="test-project",
                    static_issues=[self.static_issue],
                )

        diagnostic_log = "\n".join(logs.output)
        self.assertIn("provider_code=json_validate_failed", diagnostic_log)
        self.assertIn("parameter=response_format", diagnostic_log)
        self.assertIn("missing required properties", diagnostic_log)
        self.assertNotIn("failed_generation", diagnostic_log)
        self.assertNotIn("must_not_be_logged", diagnostic_log)
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        for required_field in (
            "recommendation", "line", "source", "confidence", "beginner_explanation",
            "problem", "cause", "impact", "fix", "example", "concept",
        ):
            self.assertIn(required_field, retry_prompt)
        for risk in ("critical", "high", "medium", "low", "info"):
            self.assertIn(risk, retry_prompt)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["failure_category"], "response_schema")
        self.assertIn("required review schema", result["fallback_reason"])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(result["issues"], [])

    def test_incomplete_issue_fields_are_rejected_and_retry_can_return_complete_issue(self):
        incomplete_payload = deepcopy(self.valid_payload)
        for field in (
            "recommendation", "line", "source", "confidence", "beginner_explanation",
        ):
            incomplete_payload["issues"][0].pop(field)

        for field in (
            "recommendation", "line", "source", "confidence", "beginner_explanation",
        ):
            payload_with_one_missing_field = deepcopy(self.valid_payload)
            payload_with_one_missing_field["issues"][0].pop(field)
            with self.subTest(field=field):
                with self.assertRaises(_InvalidAIResponse) as caught:
                    self._parse(payload_with_one_missing_field)
                self.assertIn(field, caught.exception.field)

        with self.assertRaises(_InvalidAIResponse):
            self._parse(incomplete_payload)

        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(incomplete_payload)),
            _completion(json.dumps(self.valid_payload)),
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["recommendation"], "Extract a helper.")
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        self.assertIn("Every issue must include", retry_prompt)
        self.assertIn("positive integer identifying a source line", retry_prompt)

    def test_findings_with_nonexistent_symbols_are_rejected_after_retry(self):
        invalid_payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "line": 1,
                "explanation": "The missing_helper() call is undefined.",
            }],
        }
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(invalid_payload)),
        ]
        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=None),
        ):
            result = run_ai_review(
                code="def calculate(value):\n    return value + 1\n",
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["failure_category"], "response_ungrounded")
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_ai_only_finding_without_an_identifier_is_rejected(self):
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Potential issue",
            explanation="This code could be problematic.",
            line=1,
        )

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(
                json.dumps(payload),
                [],
                "value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                "python",
            )

        self.assertEqual(caught.exception.reason, "ungrounded")
        self.assertEqual(
            caught.exception.detail,
            "no_referenced_identifier_in_finding",
        )

    def test_unavailable_parser_rejects_ai_findings_but_preserves_static_results(self):
        client = Mock()
        client.chat.completions.create.return_value = _completion(
            json.dumps(self.valid_payload)
        )
        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client") as get_gemini,
            patch(
                "app.services.ai_reviewer.source_identifiers_by_line",
                return_value=None,
            ),
        ):
            result = run_ai_review(
                code="value = 1\n",
                language="unsupported",
                project_name="test-project",
                static_issues=[self.static_issue],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["static_issues"], [self.static_issue])
        self.assertEqual(
            result["failure_category"],
            "response_source_parser_unavailable",
        )
        client.chat.completions.create.assert_called_once()
        get_gemini.assert_not_called()

    def test_ai_finding_must_ground_referenced_symbols_on_its_cited_line(self):
        payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "title": "Review of `safe`",
                "line": 2,
                "explanation": "The call to `safe` on this line is invalid.",
            }],
        }
        code = "def safe(value):\n    return value\n\nprint(safe(1))\n"

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "python")

        self.assertEqual(caught.exception.reason, "ungrounded")

    def test_ai_finding_can_reference_a_symbol_declared_on_another_line(self):
        code = (
            "class Model:\n"
            "    pass\n"
            "\n"
            "def get_value(model):\n"
            "    return model\n"
        )
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Unvalidated `model` value from `Model`",
            explanation="The `model` value has type `Model`, which is declared elsewhere.",
            line=5,
        )

        with patch("app.services.ai_reviewer.extract_statement_region") as statement_region:
            result, client = self._run([json.dumps(payload)], code=code)

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["line"], 5)
        client.chat.completions.create.assert_called_once()
        statement_region.assert_not_called()

    def test_javascript_finding_can_anchor_to_identifier_in_same_multiline_statement(self):
        code = (
            "const result = calculateTotal(\n"
            "  price,\n"
            "  quantity\n"
            ");\n"
            "console.log(result);\n"
        )
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Unexpected use of `price` in `calculateTotal`",
            explanation="The cited argument participates in this calculation.",
            line=3,
        )

        result = _parse_response(json.dumps(payload), [], code, "javascript")

        self.assertEqual(result["issues"][0]["line"], 3)

    def test_cpp_finding_can_anchor_to_identifier_in_same_multiline_statement(self):
        code = (
            "int main() {\n"
            "  auto result = calculate_total(\n"
            "    price,\n"
            "    quantity\n"
            "  );\n"
            "  return result;\n"
            "}\n"
        )
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Unexpected use of `price` in `calculate_total`",
            explanation="The cited argument participates in this calculation.",
            line=4,
        )

        result = _parse_response(json.dumps(payload), [], code, "cpp")

        self.assertEqual(result["issues"][0]["line"], 4)

    def test_calculate_salary_grounded_finding_on_multiline_statement_is_accepted(self):
        code = (
            "def calculate_salary(basic_salary, bonus, deductions=None):\n"
            "    if deductions is None:\n"
            "        deductions = []\n"
            "    total_salary = basic_salary + bonus\n"
            "    deduction = (\n"
            "        deductions[0]\n"
            "        if deductions\n"
            "        else 0\n"
            "    )\n"
            "    final_salary = total_salary - deduction\n"
            "    deductions.append(1000)\n"
            "    print(\"Employee salary calculated\")\n"
            "    return final_salary\n"
            "\n"
            "print(calculate_salary(30000, 5000, [2000]))\n"
        )
        static_issues = analyze_code(language="python", code=code)["issues"]
        self.assertEqual(
            [issue["title"] for issue in static_issues],
            ["[C0114] missing-module-docstring", "[C0116] missing-function-docstring"],
        )
        beginner = {
            "problem": "Only one deduction is applied.",
            "cause": "The calculation selects the first list item.",
            "impact": "Other deductions may be omitted.",
            "fix": "Confirm whether all entries should be included.",
            "example": "",
            "concept": "List indexing",
        }
        payload = {
            "overall_risk": "info",
            "summary": "The salary calculation has one behavior worth confirming.",
            "issues": [
                {
                    "severity": "info",
                    "category": issue["category"],
                    "title": issue["title"],
                    "explanation": issue["description"],
                    "recommendation": issue["recommendation"],
                    "line": issue["line"],
                    "source": issue["source"],
                    "confidence": "high",
                    "beginner_explanation": beginner,
                }
                for issue in static_issues
            ] + [{
                "severity": "warning",
                "category": "quality",
                "title": "Only the first `deductions` entry is used",
                "explanation": "The `deductions[0]` selection ignores later entries.",
                "recommendation": "Confirm whether every deduction should affect the total.",
                "line": 8,
                "source": "ai",
                "confidence": "medium",
                "beginner_explanation": beginner,
            }],
        }
        client = Mock()
        client.chat.completions.create.return_value = _completion(json.dumps(payload))

        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client") as get_gemini,
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=static_issues,
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(len(result["static_issues"]), 2)
        self.assertEqual(
            result["issues"][0]["title"],
            "Only the first `deductions` entry is used",
        )
        self.assertEqual(result["issues"][0]["line"], 8)
        client.chat.completions.create.assert_called_once()
        get_gemini.assert_not_called()

    def test_ungrounded_groq_response_retries_then_uses_grounded_gemini_fallback(self):
        code = (
            "def calculate_salary(basic_salary, bonus, deductions=None):\n"
            "    if deductions is None:\n"
            "        deductions = []\n"
            "    total_salary = basic_salary + bonus\n"
            "    deduction = (\n"
            "        deductions[0]\n"
            "        if deductions\n"
            "        else 0\n"
            "    )\n"
            "    final_salary = total_salary - deduction\n"
            "    deductions.append(1000)\n"
            "    print(\"Employee salary calculated\")\n"
            "    return final_salary\n"
            "\n"
            "print(calculate_salary(30000, 5000, [2000]))\n"
        )
        grounded_payload = deepcopy(self.valid_payload)
        grounded_payload["issues"][0].update(
            title="Only the first `deductions` entry is used",
            explanation="The `deductions[0]` selection ignores later entries.",
            line=8,
        )
        ungrounded_payload = deepcopy(grounded_payload)
        ungrounded_payload["issues"][0].update(
            explanation="The missing_helper() call is undefined.",
        )
        groq = Mock()
        groq.chat.completions.create.side_effect = [
            _completion(json.dumps(ungrounded_payload)),
            _completion(json.dumps(ungrounded_payload)),
        ]
        gemini = self._gemini_client(json.dumps(grounded_payload))

        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["title"], "Only the first `deductions` entry is used")
        self.assertEqual(groq.chat.completions.create.call_count, 2)
        gemini.models.generate_content.assert_called_once()
        fallback_prompt = gemini.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("could not be grounded", fallback_prompt)
        self.assertIn("issue index 0, cited line 8", fallback_prompt)
        self.assertIn("referenced_identifier_not_in_source", fallback_prompt)

    def test_identifier_in_unrelated_statement_does_not_ground_citation(self):
        code = (
            "function calculateTotal(price) {\n"
            "  return price;\n"
            "}\n"
            "const unrelated = 1;\n"
            "console.log(unrelated);\n"
        )
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Unexpected behavior in `calculateTotal` using `price`",
            explanation="The cited statement does not use either referenced identifier.",
            line=4,
        )

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "javascript")

        self.assertEqual(caught.exception.reason, "ungrounded")
        self.assertEqual(
            caught.exception.detail,
            "no_referenced_identifier_on_cited_line",
        )

    def test_blank_line_citation_is_rejected(self):
        code = "value = 1\n\nprint(value)\n"
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Review of `value`",
            explanation="The assigned value is later printed.",
            line=2,
        )

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "python")

        self.assertEqual(caught.exception.reason, "ungrounded")
        self.assertEqual(caught.exception.detail, "cited_line_blank")
        self.assertEqual(caught.exception.citation_line_candidates, ())
        retry_guidance = _grounding_retry_guidance(caught.exception)
        self.assertIn("Line 2 is blank", retry_guidance)
        self.assertIn("no safe nonblank citation candidate", retry_guidance)
        self.assertIn("Do not shift the citation", retry_guidance)

    def test_blank_line_grounding_failure_then_truncation_fails_closed(self):
        code = "value = 1\n\nprint(value)\n"
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["issues"][0].update(
            title="Review of `value`",
            explanation="The assigned value is later printed.",
            line=2,
        )
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion('{"overall_risk":"medium"', finish_reason="length"),
        ]
        static_issues = [self.static_issue]
        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch(
                "app.services.ai_reviewer._get_gemini_client",
                return_value=None,
            ) as get_gemini,
            self.assertLogs("app.services.ai_reviewer", level="WARNING") as logs,
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=static_issues,
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["static_issues"], static_issues)
        self.assertEqual(result["failure_category"], "response_truncated")
        self.assertEqual(client.chat.completions.create.call_count, 2)
        get_gemini.assert_called_once()
        self.assertIn("condition=cited_line_blank", "\n".join(logs.output))
        self.assertIn("reason=truncated", "\n".join(logs.output))
        self.assertIn("trying Gemini fallback", "\n".join(logs.output))
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("otherwise omit the finding", retry_prompt)

    def test_truncation_after_blank_citation_uses_grounded_gemini_fallback(self):
        code = "value = 1\n\nprint(value)\n"
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["issues"][0].update(
            title="Review of `value`",
            explanation="The assigned value is later printed.",
            line=2,
        )
        grounded_payload = deepcopy(self.valid_payload)
        grounded_payload["issues"][0].update(
            title="Review of `value`",
            explanation="The assigned value is later printed.",
            line=1,
        )
        groq = Mock()
        groq.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion('{"overall_risk":"medium"', finish_reason="length"),
        ]
        gemini = self._gemini_client(json.dumps(grounded_payload))

        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["line"], 1)
        self.assertEqual(groq.chat.completions.create.call_count, 2)
        gemini.models.generate_content.assert_called_once()
        gemini_prompt = gemini.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("Line 2 is blank", gemini_prompt)
        self.assertIn("include only findings that pass source grounding", gemini_prompt)

    def test_blank_multiline_citation_retries_with_same_statement_line_candidate(self):
        code = (
            "result = calculate_total(\n"
            "    price,\n"
            "\n"
            "    quantity\n"
            ")\n"
        )
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["issues"][0].update(
            title="Unexpected use of `price` in `calculate_total`",
            explanation="The `price` argument participates in this calculation.",
            line=3,
        )
        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(invalid_payload), [], code, "python")
        self.assertEqual(caught.exception.detail, "cited_line_blank")
        self.assertEqual(caught.exception.citation_line_candidates, (1, 2))

        corrected_payload = deepcopy(invalid_payload)
        corrected_payload["issues"][0]["line"] = 2
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(corrected_payload)),
        ]

        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client") as get_gemini,
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["line"], 2)
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        self.assertIn("Line 3 is blank", retry_prompt)
        self.assertIn("Candidate nonblank lines in the same parser-bounded statement", retry_prompt)
        self.assertIn(": 1, 2.", retry_prompt)
        self.assertIn("Do not shift the citation automatically", retry_prompt)
        get_gemini.assert_not_called()

    def test_blank_citation_uses_strict_gemini_fallback_after_groq_retries(self):
        code = (
            "result = calculate_total(\n"
            "    price,\n"
            "\n"
            "    quantity\n"
            ")\n"
        )
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["issues"][0].update(
            title="Unexpected use of `price` in `calculate_total`",
            explanation="The `price` argument participates in this calculation.",
            line=3,
        )
        grounded_payload = deepcopy(invalid_payload)
        grounded_payload["issues"][0]["line"] = 2
        groq = Mock()
        groq.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(invalid_payload)),
        ]
        gemini = self._gemini_client(json.dumps(grounded_payload))

        with (
            patch("app.services.ai_reviewer._get_client", return_value=groq),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=gemini),
        ):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["line"], 2)
        self.assertEqual(groq.chat.completions.create.call_count, 2)
        gemini.models.generate_content.assert_called_once()
        fallback_prompt = gemini.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("Line 3 is blank", fallback_prompt)
        self.assertIn("Candidate nonblank lines in the same parser-bounded statement", fallback_prompt)

    def test_crlf_source_uses_one_based_lines_and_rejects_line_after_eof(self):
        code = "value = 1\r\n"
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Review of `value`",
            explanation="The `value` assignment is present.",
            line=1,
        )

        result = _parse_response(json.dumps(payload), [], code, "python")

        self.assertEqual(result["issues"][0]["line"], 1)
        payload["issues"][0]["line"] = 2
        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "python")
        self.assertEqual(caught.exception.detail, "cited_line_out_of_range")

    def test_blank_line_between_function_statements_has_no_function_wide_candidates(self):
        code = (
            "def calculate(value):\n"
            "    result = value + 1\n"
            "\n"
            "    return result\n"
        )
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Review of `result`",
            explanation="The `result` value is returned.",
            line=3,
        )

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "python")

        self.assertEqual(caught.exception.detail, "cited_line_blank")
        self.assertEqual(caught.exception.citation_line_candidates, ())

    def test_redacted_private_key_preserves_review_source_line_numbers(self):
        secret = "SYNTHETIC_PRIVATE_KEY_MATERIAL"
        code = "\r\n".join([
            'private_key = """-----BEGIN PRIVATE KEY-----',
            secret,
            '-----END PRIVATE KEY-----"""',
            "",
            "value = 1",
            "",
        ])
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Review of `value`",
            explanation="The `value` assignment is present.",
            line=5,
        )
        client = Mock()
        client.chat.completions.create.return_value = _completion(json.dumps(payload))

        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code=code,
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        submitted_prompt = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        source_block = submitted_prompt.split("=== SOURCE CODE ===\n", 1)[1].split(
            "\n\nInstructions:",
            1,
        )[0]
        self.assertTrue(result["ai_available"])
        self.assertEqual(len(source_block.splitlines()), len(code.splitlines()))
        self.assertEqual(source_block.splitlines()[4], "value = 1")
        self.assertNotIn(secret, submitted_prompt)

    def test_ai_finding_can_reference_a_string_literal_in_source(self):
        examples = {
            "python": (
                'role = "admin"\nif role == "admin":\n    print(role)\n',
                2,
            ),
            "javascript": (
                'const role = "admin";\nif (role === "admin") {}\n',
                2,
            ),
            "cpp": (
                'const char* role = "admin";\nif (role == "admin") {}\n',
                2,
            ),
        }
        for language, (code, line) in examples.items():
            with self.subTest(language=language):
                payload = deepcopy(self.valid_payload)
                payload["issues"][0].update(
                    title="Hard-coded `admin` value in `role`",
                    explanation="The `role` identifier is compared with the `admin` literal here.",
                    line=line,
                )

                result = _parse_response(json.dumps(payload), [], code, language)

                self.assertEqual(
                    result["issues"][0]["title"],
                    "Hard-coded `admin` value in `role`",
                )

    def test_string_literal_elsewhere_does_not_anchor_an_ai_finding(self):
        code = (
            'role = "admin"\n'
            "active = 1\n"
            "if active:\n"
            "    process(role)\n"
        )
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Hard-coded `admin` value in `role`",
            explanation="The `role` identifier uses an unsafe `admin` literal.",
            line=2,
        )

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "python")

        self.assertEqual(caught.exception.reason, "ungrounded")
        self.assertEqual(
            caught.exception.detail,
            "no_referenced_identifier_on_cited_line",
        )

    def test_ungrounded_retry_fallback_preserves_static_findings(self):
        code = (
            "class Model:\n"
            "    pass\n"
            "\n"
            "def get_value(model):\n"
            "    return model\n"
        )
        invalid_payload = deepcopy(self.valid_payload)
        invalid_payload["issues"][0].update(
            title="Unvalidated `model` value",
            explanation="The `model` value calls `missing_helper()`.",
            line=5,
        )
        static_issue = {
            **self.static_issue,
            "title": "Static finding preserved",
        }
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(invalid_payload)),
        ]

        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=None),
        ):
            with self.assertLogs("app.services.ai_reviewer", level="WARNING") as logs:
                result = run_ai_review(
                    code=code,
                    language="python",
                    project_name="test-project",
                    static_issues=[static_issue],
                )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["failure_category"], "response_ungrounded")
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["static_issues"], [static_issue])
        self.assertEqual(client.chat.completions.create.call_count, 2)
        diagnostic_log = "\n".join(logs.output)
        self.assertIn("issue_index=0", diagnostic_log)
        self.assertIn("cited_line=5", diagnostic_log)
        self.assertIn("line_exists=True", diagnostic_log)
        self.assertIn("references_exist=False", diagnostic_log)
        self.assertIn("condition=referenced_identifier_not_in_source", diagnostic_log)
        self.assertNotIn("missing_helper", diagnostic_log)

    def test_ai_finding_cannot_ground_references_in_comments(self):
        payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "line": 3,
                "explanation": "The call to `safe` on this line is invalid.",
            }],
        }
        code = "def safe(value):\n    return value\n# safe()\n"

        with self.assertRaises(_InvalidAIResponse) as caught:
            _parse_response(json.dumps(payload), [], code, "python")

        self.assertEqual(caught.exception.reason, "ungrounded")

    def test_ai_finding_with_line_zero_is_rejected(self):
        payload = deepcopy(self.valid_payload)
        payload["issues"][0]["line"] = 0

        with self.assertRaises(_InvalidAIResponse) as caught:
            self._parse(payload)

        self.assertEqual(caught.exception.reason, "schema")
        self.assertEqual(caught.exception.field, "issues[0].line")

    def test_ungrounded_response_retries_with_grounding_guidance_and_accepts_valid_result(self):
        ungrounded_payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "line": 1,
                "explanation": "The missing_helper() call is undefined.",
            }],
        }
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(ungrounded_payload)),
            _completion(json.dumps(self.valid_payload)),
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code="value = 1\nsecond = 2\nthird = 3\ncall(value)\n",
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["issues"][0]["title"], "Repeated use of `value`")
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        self.assertIn("could not be grounded", retry_prompt)
        self.assertIn("issue index 0, cited line 1", retry_prompt)
        self.assertIn("referenced_identifier_not_in_source", retry_prompt)
        self.assertIn("valid source line number", retry_prompt)
        self.assertIn("nonblank line directly involved", retry_prompt)
        self.assertIn("within that same statement", retry_prompt)
        self.assertNotIn("invalid field `", retry_prompt)

    def test_findings_with_out_of_range_lines_are_rejected(self):
        invalid_payload = {
            **self.valid_payload,
            "issues": [{
                **self.valid_payload["issues"][0],
                "line": 99,
            }],
        }
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion(json.dumps(invalid_payload)),
            _completion(json.dumps(invalid_payload)),
        ]
        with (
            patch("app.services.ai_reviewer._get_client", return_value=client),
            patch("app.services.ai_reviewer._get_gemini_client", return_value=None),
        ):
            result = run_ai_review(
                code="def calculate(value):\n    return value + 1\n",
                language="python",
                project_name="test-project",
                static_issues=[],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["failure_category"], "response_ungrounded")

    def test_truncated_first_response_retries_with_compact_output_guidance(self):
        payload = deepcopy(self.valid_payload)
        payload["issues"][0].update(
            title="Use of `left` and `right`",
            explanation="The `left` and `right` parameters are added here.",
            line=4,
        )
        client = Mock()
        client.chat.completions.create.side_effect = [
            _completion('{"overall_risk":"medium"', finish_reason="length"),
            _completion(json.dumps(payload)),
        ]
        with patch("app.services.ai_reviewer._get_client", return_value=client):
            with self.assertLogs("app.services.ai_reviewer", level="WARNING") as logs:
                result = run_ai_review(
                    code=(
                        "first = 1\nsecond = 2\nthird = 3\n"
                        "def add(left, right): return left + right\n"
                    ),
                    language="python",
                    project_name="test-project",
                    static_issues=[],
                )

        self.assertTrue(result["ai_available"])
        self.assertEqual(client.chat.completions.create.call_count, 2)
        second_prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1]["content"]
        self.assertIn("previous response was truncated", second_prompt)
        self.assertIn("include every required property", second_prompt)
        self.assertIn("all six string properties", second_prompt)
        self.assertIn("reason=truncated", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
