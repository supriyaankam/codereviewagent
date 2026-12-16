import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from groq import APIError, APITimeoutError, AuthenticationError, BadRequestError, RateLimitError
from google.genai.errors import ClientError

from app.services import auto_fix_service


class AutoFixRateLimitTests(unittest.TestCase):
    source = "value = 1\n"
    issue = {"title": "Unsafe value", "severity": "warning", "line": 1}

    @staticmethod
    def rate_limit_error(message="", headers=None):
        response = httpx.Response(
            429,
            headers=headers or {},
            request=httpx.Request("POST", "https://api.groq.com"),
            json={"error": {"message": message}},
        )
        return RateLimitError(
            "rate limited",
            response=response,
            body=response.json(),
        )

    def gemini_client(self, corrected_code=None, *, text=None):
        client = Mock()
        if text is None:
            text = json.dumps({
                "corrected_code": corrected_code,
                "summary": "Updated the selected code.",
            })
        client.models.generate_content.return_value = SimpleNamespace(text=text)
        return client

    def run_with_groq_error(self, error, gemini):
        groq = Mock()
        groq.chat.completions.create.side_effect = error
        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {
                "GEMINI_API_KEY": "test-gemini-api-key",
                "GEMINI_AUTOFIX_MODEL": "test-gemini-autofix",
            }),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )
        return result, groq, gemini

    def run_with_groq_response(self, response, gemini):
        groq = Mock()
        groq.chat.completions.create.return_value = response
        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {
                "GEMINI_API_KEY": "test-gemini-api-key",
                "GEMINI_AUTOFIX_MODEL": "test-gemini-autofix",
            }),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )
        return result, groq, gemini

    def run_with_proposal_candidates(self, source, issues, candidates):
        provider_request = Mock(side_effect=[
            json.dumps({
                "corrected_code": candidate,
                "summary": "Updated the selected values.",
            })
            for candidate in candidates
        ])
        with (
            patch.object(auto_fix_service, "_get_client", return_value=Mock()),
            patch.object(
                auto_fix_service,
                "_request_with_gemini_fallback",
                provider_request,
            ),
        ):
            result = auto_fix_service.auto_fix_code(source, "python", issues)
        return result, provider_request

    @staticmethod
    def two_region_alignment_case():
        source = (
            "def update_values(value):\n"
            "    first = value\n"
            "\n"
            "    if value > 0:\n"
            "        second = value\n"
            "    return first + second\n"
        )
        issues = [
            {"title": "Update first value", "line": 2, "severity": "warning"},
            {"title": "Update second value", "line": 4, "severity": "warning"},
        ]
        minimal_candidate = (
            "def update_values(value):\n"
            "    first = value + 1\n"
            "\n"
            "    if value > 0:\n"
            "        second = value + 2\n"
            "    return first + second\n"
        )
        separator_changed_candidate = (
            "def update_values(value):\n"
            "    first = value + 1\n"
            "    if value > 0:\n"
            "        second = value + 2\n"
            "    return first + second\n"
        )
        return source, issues, minimal_candidate, separator_changed_candidate

    def test_groq_success_does_not_invoke_gemini(self):
        groq = Mock()
        groq.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": "value = 2\n",
                "summary": "Updated the value.",
            }))),
        ])
        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client") as gemini_factory,
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        self.assertEqual(result["provider"], "Groq")
        gemini_factory.assert_not_called()

    def test_groq_empty_content_uses_gemini_and_returns_valid_proposal(self):
        groq_response = SimpleNamespace(choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content="", refusal="provider refusal"),
            ),
        ])
        with self.assertLogs("app.services.auto_fix_service", level="WARNING") as logs:
            result, groq, gemini = self.run_with_groq_response(
                groq_response, self.gemini_client("value = 2\n")
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        self.assertEqual(result["provider"], "Gemini")
        groq.chat.completions.create.assert_called_once()
        gemini.models.generate_content.assert_called_once()
        self.assertIn("finish_reason=stop", "\n".join(logs.output))
        self.assertIn("refusal_present=True", "\n".join(logs.output))
        self.assertNotIn(self.source, "\n".join(logs.output))

    def test_groq_whitespace_only_content_uses_gemini(self):
        groq_response = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=" \n\t")),
        ])
        result, _, gemini = self.run_with_groq_response(
            groq_response, self.gemini_client("value = 2\n")
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        gemini.models.generate_content.assert_called_once()

    def test_groq_without_choices_uses_gemini(self):
        result, _, gemini = self.run_with_groq_response(
            SimpleNamespace(choices=[]), self.gemini_client("value = 2\n")
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        gemini.models.generate_content.assert_called_once()

    def test_groq_missing_message_content_uses_gemini(self):
        groq_response = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(refusal="")),
        ])
        result, _, gemini = self.run_with_groq_response(
            groq_response, self.gemini_client("value = 2\n")
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        gemini.models.generate_content.assert_called_once()

    def test_empty_groq_and_gemini_responses_preserve_original_source(self):
        groq_response = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content="")),
        ])
        result, _, gemini = self.run_with_groq_response(
            groq_response, self.gemini_client(text="")
        )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        gemini.models.generate_content.assert_called_once()

    def test_missing_groq_key_uses_gemini_and_configured_model(self):
        gemini = self.gemini_client("value = 2\n")
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini) as factory,
            patch.dict("os.environ", {
                "GEMINI_API_KEY": "test-gemini-api-key",
                "GEMINI_AUTOFIX_MODEL": "test-gemini-autofix",
            }),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        factory.assert_called_once_with(api_key="test-gemini-api-key")
        request = gemini.models.generate_content.call_args.kwargs
        self.assertEqual(request["model"], "test-gemini-autofix")
        self.assertEqual(request["contents"].splitlines()[-1], "Return the JSON object. corrected_code MUST be valid python.")
        self.assertEqual(request["config"]["response_mime_type"], "application/json")
        self.assertEqual(
            request["config"]["response_schema"],
            auto_fix_service._GEMINI_AUTOFIX_RESPONSE_SCHEMA,
        )

    def test_groq_authentication_failure_uses_gemini(self):
        request = httpx.Request("POST", "https://api.groq.com")
        response = httpx.Response(401, request=request, json={"error": {}})
        result, groq, _ = self.run_with_groq_error(
            AuthenticationError("unauthorized", response=response, body={}),
            self.gemini_client("value = 2\n"),
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        groq.chat.completions.create.assert_called_once()

    def test_groq_rate_limit_uses_gemini(self):
        gemini = self.gemini_client("value = 2\n")
        result, groq, _ = self.run_with_groq_error(
            self.rate_limit_error("Rate limit reached."),
            gemini,
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        groq.chat.completions.create.assert_called_once()
        gemini.models.generate_content.assert_called_once()

    def test_groq_timeout_uses_gemini(self):
        error = APITimeoutError(httpx.Request("POST", "https://api.groq.com"))
        result, _, _ = self.run_with_groq_error(
            error, self.gemini_client("value = 2\n")
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")

    def test_groq_api_error_uses_gemini(self):
        error = APIError(
            "provider unavailable",
            httpx.Request("POST", "https://api.groq.com"),
            body=None,
        )
        result, _, _ = self.run_with_groq_error(
            error, self.gemini_client("value = 2\n")
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")

    def test_groq_bad_request_does_not_invoke_gemini(self):
        request = httpx.Request("POST", "https://api.groq.com")
        body = {"error": {"message": "invalid parameter"}}
        response = httpx.Response(400, request=request, json=body)
        groq = Mock()
        groq.chat.completions.create.side_effect = BadRequestError(
            "Bad Request", response=response, body=body
        )
        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client") as gemini_factory,
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        gemini_factory.assert_not_called()

    def test_groq_unrelated_error_does_not_invoke_gemini(self):
        groq = Mock()
        groq.chat.completions.create.side_effect = ValueError(
            "programming error groq-api-key-sentinel submitted-credential-sentinel"
        )
        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client") as gemini_factory,
            self.assertLogs("app.services.auto_fix_service", level="ERROR") as logs,
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        gemini_factory.assert_not_called()
        self.assertNotIn("groq-api-key-sentinel", "\n".join(logs.output))
        self.assertNotIn("submitted-credential-sentinel", "\n".join(logs.output))

    def test_missing_gemini_key_preserves_original_source(self):
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client") as gemini_factory,
            patch.dict("os.environ", {"GEMINI_API_KEY": ""}),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        gemini_factory.assert_not_called()

    def test_gemini_provider_exception_preserves_original_source(self):
        gemini = Mock()
        gemini.models.generate_content.side_effect = RuntimeError("provider unavailable")
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)

    def test_invalid_gemini_json_preserves_original_source(self):
        gemini = self.gemini_client(text="not JSON")
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        self.assertIn("invalid response", result["error"])

    def test_gemini_response_missing_corrected_code_preserves_original_source(self):
        gemini = self.gemini_client(text=json.dumps({"summary": "No code."}))
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        self.assertIn("did not contain corrected_code", result["error"])

    def test_empty_gemini_response_preserves_original_source(self):
        gemini = self.gemini_client(text="")
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {
                "GEMINI_API_KEY": "test-gemini-api-key",
                "GEMINI_AUTOFIX_MODEL": "",
            }),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        gemini.models.generate_content.assert_called_once()

    def test_gemini_model_uses_configured_default_when_unset(self):
        gemini = self.gemini_client("value = 2\n")
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {
                "GEMINI_API_KEY": "test-gemini-api-key",
                "GEMINI_AUTOFIX_MODEL": "",
            }),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(
            gemini.models.generate_content.call_args.kwargs["model"],
            "gemini-3.5-flash-lite",
        )

    def test_gemini_invalid_syntax_is_rejected_by_existing_validation(self):
        gemini = self.gemini_client("def broken(:\n")
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], self.source)
        self.assertIn("syntax validation", result["error"])

    def test_gemini_out_of_region_edit_is_rejected_by_existing_gap_validation(self):
        source = (
            "def selected(value):\n"
            "    return value / 0\n"
            "\n"
            "def unrelated():\n"
            "    return 1\n"
        )
        proposed = source.replace("value / 0", "value").replace(
            "return 1", "return 2"
        )
        gemini = self.gemini_client(proposed)
        with (
            patch.object(auto_fix_service, "_get_client", return_value=None),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                source,
                "python",
                [{"title": "Possible division by zero", "line": 2, "severity": "warning"}],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertIn("beyond the selected finding regions", result["error"])

    def test_gemini_valid_proposal_passes_existing_validation_pipeline(self):
        result, _, gemini = self.run_with_groq_error(
            APITimeoutError(httpx.Request("POST", "https://api.groq.com")),
            self.gemini_client("value = 2\n"),
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], "value = 2\n")
        self.assertEqual(result["change_count"], 1)
        self.assertEqual(result["changes"][0]["original"], "value = 1")
        self.assertEqual(result["changes"][0]["fixed"], "value = 2")
        self.assertIn("re-analysis", result["summary"])
        self.assertEqual(
            gemini.models.generate_content.call_args.kwargs["config"]["system_instruction"],
            auto_fix_service._build_system_prompt("python", "python", False),
        )

    def test_gemini_provider_logs_do_not_include_keys_or_submitted_credentials(self):
        groq_key = "groq-api-key-sentinel"
        gemini_key = "gemini-api-key-sentinel"
        source_credential = "submitted-credential-sentinel"
        source = f"GEMINI_API_KEY = '{source_credential}'\n"
        groq_error = APIError(
            f"failed with {groq_key} {source_credential}",
            httpx.Request("POST", "https://api.groq.com"),
            body=None,
        )
        gemini = Mock()
        gemini.models.generate_content.side_effect = RuntimeError(
            f"failed with {gemini_key} {source_credential}"
        )
        groq = Mock()
        groq.chat.completions.create.side_effect = groq_error

        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {
                "GEMINI_API_KEY": gemini_key,
                "GROQ_API_KEY": groq_key,
            }),
            self.assertLogs("app.services.auto_fix_service", level="WARNING") as logs,
        ):
            result = auto_fix_service.auto_fix_code(
                source,
                "python",
                [{"title": "Review credential handling", "line": 1, "severity": "warning"}],
            )

        captured_logs = "\n".join(logs.output)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertNotIn(groq_key, captured_logs)
        self.assertNotIn(gemini_key, captured_logs)
        self.assertNotIn(source_credential, captured_logs)
        self.assertNotIn(
            source_credential,
            gemini.models.generate_content.call_args.kwargs["contents"],
        )

    def test_gemini_client_error_logs_safe_metadata_without_credentials(self):
        gemini_key = "gemini-diagnostic-key-sentinel"
        source_secret = "autofix-source-sentinel"
        source = f"value = '{source_secret}'\n"
        groq = Mock()
        groq.chat.completions.create.side_effect = self.rate_limit_error()
        gemini = Mock()
        gemini.models.generate_content.side_effect = ClientError(
            429,
            {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "message": (
                        f"Quota rejected {source} GEMINI_API_KEY={gemini_key}"
                    ),
                }
            },
        )

        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {
                "GEMINI_API_KEY": gemini_key,
                "GEMINI_AUTOFIX_MODEL": "gemini-autofix-test-model",
            }),
            self.assertLogs("app.services.auto_fix_service", level="WARNING") as logs,
        ):
            result = auto_fix_service.auto_fix_code(
                source, "python", [{"title": "Update value", "line": 1}],
            )

        diagnostic = "\n".join(logs.output)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertIn("http_status=429", diagnostic)
        self.assertIn("provider_code=RESOURCE_EXHAUSTED", diagnostic)
        self.assertIn("provider_category=quota_or_rate_limit", diagnostic)
        self.assertIn("model=gemini-autofix-test-model", diagnostic)
        self.assertNotIn(gemini_key, diagnostic)
        self.assertNotIn(source_secret, diagnostic)
        self.assertNotIn(source, diagnostic)

    def test_groq_truncated_candidate_retries_once_with_complete_source(self):
        source = (
            "def process():\n"
            "    value = 1\n"
            "    return True\n"
        )
        truncated = json.dumps({
            "corrected_code": "def process():\n    value = 2\n",
            "summary": "Changed the value.",
        })
        complete = json.dumps({
            "corrected_code": "def process():\n    value = 2\n    return True\n",
            "summary": "Changed the value.",
        })
        groq = Mock()
        groq.chat.completions.create.side_effect = [
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content=truncated),
            )]),
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content=complete),
            )]),
        ]

        with patch.object(auto_fix_service, "_get_client", return_value=groq):
            result = auto_fix_service.auto_fix_code(
                source,
                "python",
                [{"title": "Update value", "line": 2, "severity": "warning"}],
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(
            result["fixed_code"],
            "def process():\n    value = 2\n    return True\n",
        )
        self.assertEqual(groq.chat.completions.create.call_count, 2)
        for request in groq.chat.completions.create.call_args_list:
            self.assertIn(source, request.kwargs["messages"][1]["content"])
        retry_prompt = groq.chat.completions.create.call_args_list[1].kwargs[
            "messages"
        ][1]["content"]
        self.assertIn("immutable suffix", retry_prompt)
        self.assertIn("complete corrected_code", retry_prompt)
        self.assertIn("- finding index:0: lines 2-2", retry_prompt)
        self.assertIn("return True", retry_prompt)

    def test_repeated_truncated_responses_are_bounded_and_preserve_original(self):
        source = "def process():\n    value = 1\n    return True\n"
        truncated = json.dumps({
            "corrected_code": "def process():\n    value = 2\n",
            "summary": "Changed the value.",
        })
        groq = Mock()
        groq.chat.completions.create.side_effect = [
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content=truncated),
            )]),
            SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content=truncated),
            )]),
        ]

        with patch.object(auto_fix_service, "_get_client", return_value=groq):
            result = auto_fix_service.auto_fix_code(
                source,
                "python",
                [{"title": "Update value", "line": 2, "severity": "warning"}],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertEqual(result["proposal_status"], "rejected")
        self.assertEqual(groq.chat.completions.create.call_count, 2)

    def test_repeated_gemini_truncation_is_bounded_and_preserves_original(self):
        source = "def process():\n    value = 1\n    return True\n"
        groq = Mock()
        groq.chat.completions.create.side_effect = self.rate_limit_error()
        gemini = Mock()
        gemini.models.generate_content.return_value = SimpleNamespace(
            text=json.dumps({
                "corrected_code": "def process():\n    value = 2\n",
                "summary": "Changed the value.",
            }),
            candidates=[SimpleNamespace(finish_reason="MAX_TOKENS")],
        )

        with (
            patch.object(auto_fix_service, "_get_client", return_value=groq),
            patch.object(auto_fix_service.genai, "Client", return_value=gemini),
            patch.dict("os.environ", {"GEMINI_API_KEY": "test-gemini-api-key"}),
        ):
            result = auto_fix_service.auto_fix_code(
                source,
                "python",
                [{"title": "Update value", "line": 2, "severity": "warning"}],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertEqual(result["proposal_status"], "rejected")
        self.assertEqual(groq.chat.completions.create.call_count, 2)
        self.assertEqual(gemini.models.generate_content.call_count, 2)

    def test_http_429_reports_rpm_and_retry_after(self):
        client = Mock()
        client.chat.completions.create.side_effect = self.rate_limit_error(
            "Rate limit reached for requests per minute (RPM).",
            {"retry-after": "30"},
        )

        with (
            patch.object(auto_fix_service, "_get_client", return_value=client),
            patch.object(auto_fix_service, "_request_gemini_response", return_value=None),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertFalse(result["ai_available"])
        self.assertIn("requests per minute (RPM)", result["error"])
        self.assertIn("Retry in about 30 seconds", result["error"])
        self.assertIn("No automatic retry was made", result["error"])
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_reset_header_is_used_when_retry_after_is_missing(self):
        client = Mock()
        client.chat.completions.create.side_effect = self.rate_limit_error(
            "Rate limit reached for tokens per minute (TPM).",
            {"x-ratelimit-reset-tokens": "1m2.5s"},
        )

        with (
            patch.object(auto_fix_service, "_get_client", return_value=client),
            patch.object(auto_fix_service, "_request_gemini_response", return_value=None),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertIn("tokens per minute (TPM)", result["error"])
        self.assertIn("Retry in about 63 seconds", result["error"])

    def test_missing_retry_headers_gives_quota_guidance_without_retry(self):
        client = Mock()
        client.chat.completions.create.side_effect = self.rate_limit_error(
            "Rate limit reached."
        )

        with (
            patch.object(auto_fix_service, "_get_client", return_value=client),
            patch.object(auto_fix_service, "_request_gemini_response", return_value=None),
        ):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertIn("Groq did not provide a retry time", result["error"])
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_groq_client_disables_sdk_automatic_retries(self):
        with (
            patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}),
            patch.object(auto_fix_service, "Groq") as groq_client,
        ):
            auto_fix_service._get_client()

        groq_client.assert_called_once_with(api_key="test-key", max_retries=0)

    def test_successful_autofix_returns_proposed_code(self):
        corrected = "value = 2\n"
        response = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": corrected,
                "changes": [{"issue": "Unsafe value", "change": "Updated value."}],
                "summary": "Updated the value.",
            }))),
        ])
        client = Mock()
        client.chat.completions.create.return_value = response

        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_code(
                self.source, "python", [self.issue]
            )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], corrected)
        client.chat.completions.create.assert_called_once()
        self.assertEqual(
            client.chat.completions.create.call_args.kwargs["model"],
            auto_fix_service.DEFAULT_FIX_MODEL,
        )
        self.assertEqual(
            client.chat.completions.create.call_args.kwargs["max_tokens"],
            auto_fix_service.MAX_FIX_COMPLETION_TOKENS,
        )
        self.assertEqual(result["change_count"], 1)
        self.assertEqual(result["changes"][0]["original"], "value = 1")
        self.assertEqual(result["changes"][0]["fixed"], "value = 2")
        self.assertIn("re-analysis", result["summary"])

    def test_java_and_javascript_proposals_require_valid_target_language_syntax(self):
        examples = (
            ("java", "class Sample { int value = 1; }\n", "class Sample { int value = 2; }\n", "class Sample {"),
            ("javascript", "const value = 1;\n", "const value = 2;\n", "function broken( {\n"),
        )
        for language, original, corrected, invalid in examples:
            with self.subTest(language=language):
                def response_for(code):
                    return SimpleNamespace(choices=[
                        SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                            "corrected_code": code,
                            "changes": [{"issue": "claimed", "change": "not verified"}],
                            "summary": "Claimed every issue was fixed.",
                        })))
                    ])

                for candidate, accepted in ((corrected, True), (invalid, False)):
                    client = Mock()
                    client.chat.completions.create.return_value = response_for(candidate)
                    with patch.object(auto_fix_service, "_get_client", return_value=client):
                        result = auto_fix_service.auto_fix_code(
                            original,
                            language,
                            [{"title": "Selected issue", "severity": "warning", "line": 1}],
                        )
                    self.assertEqual(result["ai_available"], accepted)
                    if accepted:
                        self.assertEqual(result["fixed_code"], corrected)
                        self.assertEqual(result["change_count"], 1)
                        self.assertEqual(result["changes"][0]["original"].strip(), original.strip())
                        self.assertEqual(result["changes"][0]["fixed"].strip(), corrected.strip())
                        self.assertNotIn("Claimed every issue", result["summary"])
                    else:
                        self.assertEqual(result["fixed_code"], original)
                        self.assertIn("syntax validation", result["error"])

    def test_java_and_javascript_whole_file_fixes_cannot_change_unrelated_functions(self):
        examples = (
            (
                "java",
                "class Sample {\n  int broken(int value) {\n    return value / 0;\n  }\n  int other() {\n    return 1;\n  }\n}\n",
                "class Sample {\n  int broken(int value) {\n    return value;\n  }\n  int other() {\n    return 2;\n  }\n}\n",
                3,
            ),
            (
                "javascript",
                "function broken(value) {\n  return value / 0;\n}\nfunction other() {\n  return 1;\n}\n",
                "function broken(value) {\n  return value;\n}\nfunction other() {\n  return 2;\n}\n",
                2,
            ),
        )
        for language, original, proposed, line in examples:
            with self.subTest(language=language):
                client = Mock()
                client.chat.completions.create.return_value = SimpleNamespace(choices=[
                    SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                        "corrected_code": proposed,
                        "changes": [],
                        "summary": "Two functions were changed.",
                    })))
                ])
                with patch.object(auto_fix_service, "_get_client", return_value=client):
                    result = auto_fix_service.auto_fix_code(
                        original,
                        language,
                        [{
                            "title": "Possible division by zero",
                            "severity": "warning",
                            "category": "correctness",
                            "source": "tree_sitter",
                            "line": line,
                        }],
                    )

                self.assertFalse(result["ai_available"])
                self.assertEqual(result["fixed_code"], original)
                self.assertIn("beyond the selected finding regions", result["error"])

    def test_cpp_current_program_allows_fixes_for_multiple_actionable_findings(self):
        original = (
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
        corrected = original.replace(
            "i <= values.size()", "i < values.size()"
        ).replace(
            "return total / values.size();",
            "return values.empty() ? 0 : total / values.size();",
        )
        issues = [
            {
                "title": "Loop may access past the end of the vector",
                "line": 4,
                "severity": "warning",
                "category": "correctness",
                "source": "tree_sitter",
            },
            {
                "title": "Division may occur when the vector is empty",
                "line": 7,
                "severity": "warning",
                "category": "correctness",
                "source": "tree_sitter",
            },
            {
                "title": "Consider clearer variable naming",
                "line": 0,
                "severity": "info",
                "category": "style",
                "source": "ai",
            },
        ]
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": corrected,
                "changes": [],
                "summary": "Proposed the selected corrections.",
            })))
        ])
        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_code(original, "cpp", issues)

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], corrected)
        self.assertIn("i < values.size()", result["fixed_code"])
        self.assertIn("values.empty()", result["fixed_code"])
        self.assertIn("int unrelated() { return 0; }", result["fixed_code"])

    def test_c_multiline_finding_accepts_confined_fix_and_rejects_unrelated_edit(self):
        original = (
            "int calculate(int input) {\n"
            "    int adjusted = input;\n"
            "    int result = adjusted + 1;\n"
            "    return result;\n"
            "}\n"
            "\n"
            "int unrelated(void) {\n"
            "    return 9;\n"
            "}\n"
        )
        corrected = original.replace(
            "int adjusted = input;", "int adjusted = input > 0 ? input : 0;"
        ).replace("int result = adjusted + 1;", "int result = adjusted;")
        issue = {
            "title": "Invalid input calculation",
            "line": 2,
            "end_line": 3,
            "severity": "error",
            "category": "correctness",
            "source": "tree_sitter",
        }

        def run(proposed):
            client = Mock()
            client.chat.completions.create.return_value = SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                    "corrected_code": proposed,
                    "changes": [],
                    "summary": "Generated proposal.",
                })))
            ])
            with patch.object(auto_fix_service, "_get_client", return_value=client):
                return auto_fix_service.auto_fix_code(original, "c", [issue])

        accepted = run(corrected)
        self.assertTrue(accepted["ai_available"])
        self.assertEqual(accepted["fixed_code"], corrected)
        self.assertIn("return 9;", accepted["fixed_code"])

        rejected = run(corrected.replace("return 9;", "return 10;"))
        self.assertFalse(rejected["ai_available"])
        self.assertEqual(rejected["fixed_code"], original)
        self.assertIn("beyond the selected finding regions", rejected["error"])

    def test_bulk_c_autofix_omits_line_zero_finding_and_keeps_located_regions(self):
        original = (
            "int calculate(int input) {\n"
            "    int adjusted = input;\n"
            "    return adjusted;\n"
            "}\n"
            "int untouched(void) {\n"
            "    return 9;\n"
            "}\n"
        )
        corrected = original.replace(
            "int adjusted = input;", "int adjusted = input + 1;"
        )
        issues = [
            {"title": "Located calculation", "line": 2, "severity": "warning"},
            {"title": "Unlocated review finding", "line": 0, "severity": "warning"},
        ]
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": corrected,
                "changes": [],
                "summary": "Corrected the calculation.",
            })))
        ])

        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_code(original, "c", issues)

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], corrected)
        self.assertEqual(result["unlocated_issue_count"], 1)
        self.assertIn("int untouched(void)", result["fixed_code"])
        request = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("Located calculation", request)
        self.assertNotIn("Unlocated review finding", request)
        self.assertIn("Do not modify code for those findings", request)

    def test_c_region_validation_rejects_invalid_spans_and_unmappable_regions(self):
        source = (
            "int calculate(void) {\n"
            "    return 1;\n"
            "}\n"
            "int untouched(void) {\n"
            "    return 9;\n"
            "}\n"
        )
        proposed = source.replace("return 1;", "return 2;")
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source, proposed, "c", [{"line": 2, "end_line": 99}],
        ))
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source, proposed, "c", [{"line": 0}],
        ))
        with patch.object(auto_fix_service, "extract_statement_region", return_value=None):
            self.assertFalse(auto_fix_service._changes_confined_to_findings(
                source, proposed, "c", [{"line": 2}],
            ))

    def test_c_crlf_and_terminal_newline_normalization_preserve_outside_source(self):
        source = (
            "int calculate(void) {\r\n"
            "    return 1;\r\n"
            "}\r\n"
            "int untouched(void) {\r\n"
            "    return 9;\r\n"
            "}\r\n"
        )
        proposed = source.replace("return 1;", "return 2;").replace("\r\n", "\n").rstrip("\n")
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, proposed, "c", [{"line": 2}],
        ))
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source, proposed.replace("return 9;", "return 10;"), "c", [{"line": 2}],
        ))

    def test_cpp_multiple_finding_fix_still_rejects_unrelated_edits(self):
        original = (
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
        unsafe = original.replace("i <= values.size()", "i < values.size()").replace(
            "return total / values.size();",
            "return values.empty() ? 0 : total / values.size();",
        ).replace("int unrelated() { return 0; }", "int unrelated() { return 99; }")
        issues = [
            {"title": "Loop bound", "line": 4, "severity": "warning", "category": "correctness", "source": "tree_sitter"},
            {"title": "Possible zero division", "line": 7, "severity": "warning", "category": "correctness", "source": "tree_sitter"},
            {"title": "Naming style", "line": 0, "severity": "info", "category": "style", "source": "ai"},
        ]
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "corrected_code": unsafe,
                "changes": [],
                "summary": "Proposed changes.",
            })))
        ])
        with patch.object(auto_fix_service, "_get_client", return_value=client):
            result = auto_fix_service.auto_fix_code(original, "cpp", issues)

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], original)
        self.assertIn("beyond the selected finding regions", result["error"])

    def test_cpp_multi_function_correction_accepts_newline_normalization_and_rejects_unrelated_edit(self):
        # 29-line representative of the manual case: the submitted Windows
        # source is CRLF, while the model returns normal LF line endings.
        original = "\r\n".join((
            "#include <string>",
            "#include <vector>",
            "struct Student {",
            "    std::string name;",
            "};",
            "float calculateAverage(const std::vector<int>& marks) {",
            "    int total = 0;",
            "    for (std::size_t i = 0; i <= marks.size(); ++i) {",
            "        total += marks[i];",
            "    }",
            "    return static_cast<float>(total) / marks.size();",
            "}",
            "std::string getStudentName(Student* student) {",
            "    return student->name;",
            "}",
            "int main() {",
            '    Student student{"Ada"};',
            "    std::vector<int> marks{1, 2};",
            "    auto average = calculateAverage(marks);",
            "    auto name = getStudentName(nullptr);",
            "    return static_cast<int>(average + name.size());",
            "}",
            "int unrelated() {",
            "    return 7;",
            "}",
            "// informational findings below are unrelated to the edits",
            "",
            "",
            "",
        )) + "\r\n"
        corrected = original.replace("i <= marks.size()", "i < marks.size()")
        corrected = corrected.replace(
            "    return student->name;",
            "    if (student == nullptr) { return {}; }\n    return student->name;",
        ).replace(
            "getStudentName(nullptr)", "getStudentName(&student)"
        ).replace("\r\n", "\n")
        issues = [
            {"title": "Loop boundary", "line": 8, "severity": "warning", "category": "correctness"},
            {"title": "Possible null dereference", "line": 14, "severity": "error", "category": "correctness"},
            {"title": "Null pointer argument", "line": 20, "severity": "warning", "category": "correctness"},
            {"title": "Naming style", "line": 3, "severity": "info", "category": "style"},
            {"title": "Comment style", "line": 26, "severity": "info", "category": "style"},
        ]

        def run(proposed):
            client = Mock()
            client.chat.completions.create.return_value = SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                    "corrected_code": proposed,
                    "changes": [],
                    "summary": "Proposal.",
                })))
            ])
            with patch.object(auto_fix_service, "_get_client", return_value=client):
                return auto_fix_service.auto_fix_code(original, "cpp", issues)

        accepted = run(corrected)
        self.assertTrue(accepted["ai_available"])
        self.assertIn("i < marks.size()", accepted["fixed_code"])
        self.assertIn("student == nullptr", accepted["fixed_code"])
        self.assertIn("getStudentName(&student)", accepted["fixed_code"])
        self.assertIn("return 7;", accepted["fixed_code"])

        unrelated_edit = corrected.replace("return 7;", "return 8;")
        rejected = run(unrelated_edit)
        self.assertFalse(rejected["ai_available"])
        self.assertEqual(rejected["fixed_code"], original)
        self.assertIn("beyond the selected finding regions", rejected["error"])

    def test_cpp_confinement_handles_overlapping_and_adjacent_finding_regions(self):
        overlapping_source = (
            "#include <vector>\n"
            "int sum(const std::vector<int>& values) {\n"
            "    int total = 0;\n"
            "    for (std::size_t i = 0; i <= values.size(); ++i) {\n"
            "        total += values[i];\n"
            "    }\n"
            "    return total;\n"
            "}\n"
        )
        overlapping_fixed = overlapping_source.replace(
            "i <= values.size()", "i < values.size()"
        ).replace("total += values[i];", "total += values.at(i);")
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            overlapping_source,
            overlapping_fixed,
            "cpp",
            [{"line": 4}, {"line": 5}],
        ))

        adjacent_source = (
            "int calculate() {\n"
            "    int value = 0;\n"
            "    value++;\n"
            "    value += 2;\n"
            "    return value;\n"
            "}\n"
        )
        adjacent_fixed = adjacent_source.replace("value++;", "value += 1;").replace(
            "value += 2;", "value += 3;"
        )
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            adjacent_source,
            adjacent_fixed,
            "cpp",
            [{"line": 3}, {"line": 4}],
        ))

    def test_adjacent_python_findings_can_delete_lines_across_blank_gap(self):
        source = (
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
        proposed = (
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
        issues = [
            {"title": "Hardcoded credential", "line": 2, "severity": "critical"},
            {
                "title": "[W0612] unused-variable password",
                "line": 2,
                "column": 5,
                "severity": "warning",
            },
            {
                "title": "[W0612] unused-variable temp",
                "line": 3,
                "column": 4,
                "severity": "warning",
            },
            {"title": "Reject negative withdrawal", "line": 5, "severity": "warning"},
        ]
        diagnostics = {}

        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source,
            proposed,
            "python",
            issues,
            diagnostics=diagnostics,
        ))
        self.assertEqual(diagnostics, {
            "accepted": True,
            "reason": "preserved_source_gaps_unchanged",
        })

        removed_separator = proposed.replace("\n\n    if", "\n    if", 1)
        removed_gap_diagnostics = {}
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            removed_separator,
            "python",
            issues,
            diagnostics=removed_gap_diagnostics,
        ))
        self.assertEqual(
            removed_gap_diagnostics["reason"],
            "ambiguous_immutable_source_alignment",
        )

        unrelated_edit = proposed.replace(
            "print(withdraw_money(5000, 1000))",
            "print(withdraw_money(5000, 1))",
        )
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            unrelated_edit,
            "python",
            issues,
        ))

    def test_minimal_edits_in_two_regions_preserve_immutable_blank_separator(self):
        source, issues, minimal_candidate, _ = self.two_region_alignment_case()

        self.assertEqual(
            [
                auto_fix_service._parser_finding_region(source, "python", issue)
                for issue in issues
            ],
            [(2, 2), (4, 5)],
        )
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, minimal_candidate, "python", issues,
        ))

    def test_edit_to_immutable_blank_separator_is_rejected(self):
        source, issues, _, separator_changed_candidate = self.two_region_alignment_case()
        diagnostics = {}

        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            separator_changed_candidate,
            "python",
            issues,
            diagnostics=diagnostics,
        ))
        self.assertEqual(
            diagnostics["reason"],
            "ambiguous_immutable_source_alignment",
        )

    def test_ambiguous_gap_retries_with_minimal_prompt_and_confined_candidate(self):
        source, issues, minimal_candidate, separator_changed_candidate = (
            self.two_region_alignment_case()
        )

        result, provider_request = self.run_with_proposal_candidates(
            source,
            issues,
            [separator_changed_candidate, minimal_candidate],
        )

        self.assertEqual(provider_request.call_count, 2)
        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], minimal_candidate)
        retry_prompt = provider_request.call_args_list[1].args[3]
        self.assertIn("smallest possible edits", retry_prompt)
        self.assertIn("including blank lines and separators", retry_prompt)
        self.assertIn("Do not add variables, imports, helper functions", retry_prompt)
        self.assertIn(source, retry_prompt)
        self.assertNotIn("import ", result["fixed_code"])
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, result["fixed_code"], "python", issues,
        ))

    def test_second_gap_validation_failure_preserves_original_source(self):
        source, issues, _, separator_changed_candidate = self.two_region_alignment_case()

        result, provider_request = self.run_with_proposal_candidates(
            source,
            issues,
            [separator_changed_candidate, separator_changed_candidate],
        )

        self.assertEqual(provider_request.call_count, 2)
        self.assertFalse(result["ai_available"])
        self.assertEqual(result["fixed_code"], source)
        self.assertEqual(result["proposal_status"], "rejected")
        self.assertIn("original source was preserved", result["summary"])
        self.assertNotIn("fixed", result["summary"].lower())

    def test_missing_immutable_function_prefix_retries_without_losing_source(self):
        source = (
            "def process(value):\n"
            "    marker = value\n"
            "    amount = value\n"
            "    query = amount\n"
            "\n"
            "    status = 'ready'\n"
            "    result = status\n"
            "    final = result\n"
            "# trailing source\n"
        )
        prefix_missing_candidate = (
            "marker = value\n"
            "amount = value + 1\n"
            "query = amount + 1\n"
            "\n"
            "status = 'ready'\n"
            "result = status\n"
            "final = result\n"
            "# trailing source\n"
        )
        valid_retry_candidate = (
            "def process(value):\n"
            "    marker = value\n"
            "    amount = value + 1\n"
            "    query = amount + 1\n"
            "\n"
            "    status = 'ready'\n"
            "    result = status\n"
            "    final = result\n"
            "# trailing source\n"
        )
        issues = [
            {"title": "Update amount", "line": 3, "severity": "warning"},
            {"title": "Update query", "line": 4, "severity": "warning"},
            {"title": "Repeated query finding", "line": 4, "severity": "warning"},
        ]
        diagnostics = {}

        self.assertEqual(len(source.splitlines()), 9)
        self.assertEqual(len(prefix_missing_candidate.splitlines()), 8)
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            prefix_missing_candidate,
            "python",
            issues,
            diagnostics=diagnostics,
        ))
        self.assertEqual(diagnostics["reason"], "immutable_prefix_changed")

        result, provider_request = self.run_with_proposal_candidates(
            source,
            issues,
            [prefix_missing_candidate, valid_retry_candidate],
        )

        self.assertEqual(provider_request.call_count, 2)
        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], valid_retry_candidate)
        retry_prompt = provider_request.call_args_list[1].args[3]
        self.assertIn(source, retry_prompt)
        self.assertIn("- finding index:0: lines 3-3", retry_prompt)
        self.assertIn("- finding index:1: lines 4-4", retry_prompt)
        self.assertIn("- finding index:2: lines 4-4", retry_prompt)
        self.assertIn("immutable prefix lines 1-2", retry_prompt)
        self.assertIn("function or class definitions", retry_prompt)
        self.assertIn("\n\n    status = 'ready'\n", result["fixed_code"])
        self.assertTrue(result["fixed_code"].endswith("# trailing source\n"))

    def test_redacted_immutable_prefix_is_restored_before_preservation_validation(self):
        secret = "local-secret-sentinel"
        source = (
            "def process(value):\n"
            f"    password = '{secret}'\n"
            "    amount = value\n"
            "    query = amount\n"
            "\n"
            "    status = 'ready'\n"
            "    result = status\n"
            "    final = result\n"
            "# trailing source\n"
        )
        redacted_candidate = (
            "def process(value):\n"
            "    password = '********'\n"
            "    amount = value + 1\n"
            "    query = amount + 1\n"
            "\n"
            "    status = 'ready'\n"
            "    result = status\n"
            "    final = result\n"
            "# trailing source\n"
        )
        expected = source.replace(
            "    amount = value\n    query = amount\n",
            "    amount = value + 1\n    query = amount + 1\n",
        )
        issues = [
            {"title": "Update amount", "line": 3, "severity": "warning"},
            {"title": "Update query", "line": 4, "severity": "warning"},
        ]

        result, provider_request = self.run_with_proposal_candidates(
            source,
            issues,
            [redacted_candidate],
        )

        self.assertTrue(result["ai_available"])
        self.assertEqual(result["fixed_code"], expected)
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, result["fixed_code"], "python", issues,
        ))
        self.assertNotIn(secret, provider_request.call_args.args[3])
        self.assertIn("password = '********'", provider_request.call_args.args[3])

    def test_deleting_a_line_between_repeated_immutable_lines_is_aligned(self):
        source = (
            "def calculate():\n"
            "    value = 1\n"
            "    temp = value\n"
            "    value = 1\n"
            "    return value\n"
        )
        proposed = (
            "def calculate():\n"
            "    value = 1\n"
            "    value = 1\n"
            "    return value\n"
        )

        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source,
            proposed,
            "python",
            [{"title": "Unused variable temp", "line": 3, "severity": "warning"}],
        ))

    def test_repeated_identical_lines_before_and_after_finding_are_preserved(self):
        source = (
            "def calculate():\n"
            "    repeated = 1\n"
            "    target = 0\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        targeted_fix = source.replace("target = 0", "target = 1")
        issue = [{"title": "Correct target", "line": 3}]

        self.assertEqual(
            auto_fix_service._parser_finding_region(source, "python", issue[0]),
            (3, 3),
        )
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, targeted_fix, "python", issue,
        ))

        for unrelated_change in (
            targeted_fix.replace("repeated = 1", "repeated = 2", 1),
            targeted_fix.replace("repeated = 1", "repeated = 2", 2),
        ):
            with self.subTest(proposed=unrelated_change):
                diagnostics = {}
                self.assertFalse(auto_fix_service._changes_confined_to_findings(
                    source,
                    unrelated_change,
                    "python",
                    issue,
                    diagnostics=diagnostics,
                ), msg=f"Unrelated repeated line was accepted: {diagnostics}")

    def test_deletion_inside_finding_rejects_modification_to_repeated_line_outside(self):
        source = (
            "def calculate():\n"
            "    repeated = 1\n"
            "    temp = repeated\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        targeted_deletion = source.replace("    temp = repeated\n", "")
        issue = [{"title": "Unused variable temp", "line": 3}]

        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, targeted_deletion, "python", issue,
        ))

        unrelated_change = targeted_deletion.replace(
            "    repeated = 1\n",
            "    repeated = 2\n",
            2,
        )
        diagnostics = {}
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            unrelated_change,
            "python",
            issue,
            diagnostics=diagnostics,
        ), msg=f"Deletion plus unrelated repeated-line edit was accepted: {diagnostics}")

    def test_repeated_blank_gap_does_not_authorize_an_inserted_repeated_statement(self):
        source = (
            "def f():\n"
            "    repeated = 1\n"
            "    bad = 0\n"
            "\n"
            "\n"
            "    bad2 = 0\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        targeted_fix = source.replace("bad = 0", "bad = 1").replace(
            "bad2 = 0", "bad2 = 1"
        )
        unrelated_insertion = targeted_fix.replace(
            "    bad2 = 1\n",
            "    repeated = 1\n"
            "    bad2 = 1\n",
        )
        issues = [
            {"title": "Correct first value", "line": 3},
            {"title": "Correct second value", "line": 6},
        ]
        self.assertEqual(
            [
                auto_fix_service._parser_finding_region(source, "python", issue)
                for issue in issues
            ],
            [(3, 3), (6, 6)],
        )
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, targeted_fix, "python", issues,
        ))

        diagnostics = {}
        accepted = auto_fix_service._changes_confined_to_findings(
            source,
            unrelated_insertion,
            "python",
            issues,
            diagnostics=diagnostics,
        )
        self.assertFalse(
            accepted,
            msg=(
                "Inserted a repeated statement into an immutable blank-line gap, "
                f"but validation returned {diagnostics}.\n"
                f"Finding locations: {issues!r}\n"
                f"Source:\n{source}\nProposed:\n{unrelated_insertion}"
            ),
        )

    def test_ambiguous_targeted_insertions_and_deletions_fail_closed(self):
        source = (
            "def f():\n"
            "    repeated = 1\n"
            "    bad = 0\n"
            "\n"
            "    bad2 = 0\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        targeted_fix = (
            "def f():\n"
            "    repeated = 1\n"
            "    bad = 1\n"
            "    extra = 2\n"
            "\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        issues = [
            {"title": "Correct first value", "line": 3},
            {"title": "Remove second value", "line": 5},
        ]
        diagnostics = {}
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            targeted_fix,
            "python",
            issues,
            diagnostics=diagnostics,
        ), msg=f"Ambiguous target mapping was accepted: {diagnostics}")
        self.assertEqual(
            diagnostics["reason"],
            "ambiguous_immutable_source_alignment",
        )

        unrelated_change = targeted_fix.replace(
            "    repeated = 1\n",
            "    repeated = 2\n",
            2,
        )
        diagnostics = {}
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            unrelated_change,
            "python",
            issues,
            diagnostics=diagnostics,
        ), msg=f"Line shifts masked an outside edit: {diagnostics}")

    def test_insertions_and_deletions_inside_a_finding_region_are_allowed(self):
        source = (
            "def f():\n"
            "    repeated = 1\n"
            "    if flag:\n"
            "        keep = 1\n"
            "        remove = 0\n"
            "        tail = 1\n"
            "        obsolete = 2\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        targeted_fix = (
            "def f():\n"
            "    repeated = 1\n"
            "    if flag:\n"
            "        guard = 1\n"
            "        keep = 1\n"
            "        tail = 1\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        issue = [{"title": "Validate block", "line": 3, "end_line": 7}]
        self.assertEqual(
            auto_fix_service._parser_finding_region(source, "python", issue[0]),
            (3, 7),
        )
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, targeted_fix, "python", issue,
        ))

        unrelated_change = targeted_fix.replace(
            "    repeated = 1\n",
            "    repeated = 2\n",
            2,
        )
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source, unrelated_change, "python", issue,
        ))

    def test_repeated_blocks_do_not_allow_changes_to_an_unrelated_function(self):
        source = (
            "def first():\n"
            "    repeated = 1\n"
            "    target = 0\n"
            "    return repeated\n"
            "\n"
            "def second():\n"
            "    repeated = 1\n"
            "    target = 0\n"
            "    return repeated\n"
            "\n"
            "def third():\n"
            "    repeated = 1\n"
            "    return repeated\n"
        )
        targeted_fix = source.replace("    target = 0\n", "    target = 1\n", 1)
        unrelated_change = targeted_fix.replace(
            "def second():\n"
            "    repeated = 1\n"
            "    target = 0\n"
            "    return repeated\n",
            "def second():\n"
            "    repeated = 1\n"
            "    target = 0\n"
            "    return 0\n",
        )
        issue = [{"title": "Correct target", "line": 3}]

        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            source, targeted_fix, "python", issue,
        ))
        diagnostics = {}
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            source,
            unrelated_change,
            "python",
            issue,
            diagnostics=diagnostics,
        ), msg=f"Changed a repeated block outside the finding: {diagnostics}")

    def test_character_diff_region_validation_is_shared_across_languages(self):
        examples = (
            (
                "python",
                "def compute(items):\n    total = 0\n    for i in range(len(items) + 1):\n        total += items[i]\n    return total\n\ndef untouched():\n    return 7\n",
                "def compute(items):\n    total = 0\n\n    for i in range(len(items)):\n        total += items[i]\n    return total\n\ndef untouched():\n    return 7\n",
                3,
                "return 7",
                "return 8",
            ),
            (
                "javascript",
                "function compute(items) {\n  let total = 0;\n  for (let i = 0; i <= items.length; i++) {\n    total += items[i];\n  }\n  return total;\n}\nfunction untouched() { return 7; }\n",
                "function compute(items) {\n  let total = 0;\n  for (let i = 0; i < items.length; i++) {\n\n    total += items[i];\n  }\n  return total;\n}\nfunction untouched() { return 7; }\n",
                3,
                "return 7;",
                "return 8;",
            ),
            (
                "java",
                "class Example {\n  static int compute(int[] items) {\n    int total = 0;\n    for (int i = 0; i <= items.length; i++) {\n      total += items[i];\n    }\n    return total;\n  }\n  static int untouched() { return 7; }\n}\n",
                "class Example {\n  static int compute(int[] items) {\n    int total = 0;\n    for (int i = 0; i < items.length; i++) {\n\n      total += items[i];\n    }\n    return total;\n  }\n  static int untouched() { return 7; }\n}\n",
                4,
                "return 7;",
                "return 8;",
            ),
        )
        for language, original, proposed, line, unrelated, changed in examples:
            with self.subTest(language=language):
                self.assertTrue(auto_fix_service._changes_confined_to_findings(
                    original, proposed, language, [{"line": line}],
                ))
                self.assertFalse(auto_fix_service._changes_confined_to_findings(
                    original, proposed.replace(unrelated, changed), language, [{"line": line}],
                ))

    def test_blank_line_shifts_do_not_mask_outside_region_changes(self):
        examples = (
            (
                "cpp",
                "int compute() {\n    return 1;\n}\n\nint untouched() {\n    return 7;\n}\n",
                "int compute() {\n    return 2;\n}\nint untouched() {\n    return 7;\n}\n",
                2,
            ),
            (
                "javascript",
                "function compute() {\n  return 1;\n}\n\nfunction untouched() {\n  return 7;\n}\n",
                "function compute() {\n  return 2;\n}\nfunction untouched() {\n  return 7;\n}\n",
                2,
            ),
        )
        for language, original, proposed, line in examples:
            with self.subTest(language=language):
                self.assertFalse(auto_fix_service._changes_confined_to_findings(
                    original, proposed, language, [{"line": line}],
                ))

    def test_eof_newline_difference_is_ignored_but_truncation_is_rejected(self):
        original = "int compute() {\n    return 1;\n}\n"
        self.assertTrue(auto_fix_service._changes_confined_to_findings(
            original, original[:-1], "cpp", [{"line": 2}],
        ))
        truncated = "int compute() {\n    return 1;\n"
        self.assertFalse(auto_fix_service._changes_confined_to_findings(
            original, truncated, "cpp", [{"line": 2}],
        ))

    def test_cpp_region_rejection_logs_locations_and_ranges_without_source(self):
        source = (
            "int calculate() {\n"
            "    int value = 0;\n"
            "    value++;\n"
            "    return value;\n"
            "}\n"
            "int unrelated() {\n"
            "    return 73;\n"
            "}\n"
        )
        proposed = source.replace("value++;", "value += 1;").replace("return 73;", "return 74;")
        issues = [{"finding_id": "cpp-finding-1", "line": 3}]
        with self.assertLogs(auto_fix_service.logger, level="WARNING") as captured:
            self.assertFalse(auto_fix_service._changes_confined_to_findings(
                source, proposed, "cpp", issues,
            ))

        diagnostic = "\n".join(captured.output)
        self.assertIn("validator=preserved-gaps-v5", diagnostic)
        self.assertIn("source_fingerprint=", diagnostic)
        self.assertIn("immutable_suffix_changed_or_truncated", diagnostic)
        self.assertIn("cpp-finding-1", diagnostic)
        self.assertIn("permitted_region_count=1", diagnostic)
        self.assertIn("changed_line_ranges=", diagnostic)
        self.assertNotIn("return 73", diagnostic)
        self.assertNotIn("return 74", diagnostic)


if __name__ == "__main__":
    unittest.main()
