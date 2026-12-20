import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

from app.routers import github_review_ingest


def _request(payload, secret):
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    headers = [
        (b"content-type", b"application/json"),
        (b"x-codeguard-signature", f"sha256={signature}".encode("ascii")),
    ]
    delivered = False

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.request", "body": b"", "more_body": False}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/internal/github/review-findings",
        "headers": headers,
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
        "scheme": "http",
    }, receive)


class GitHubReviewIngestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.secret = "test-signing-secret"
        self.payload = {
            "repository_id": "101",
            "full_name": "acme/api",
            "review_id": "run-123:1",
            "pull_number": 5,
            "head_sha": "a" * 40,
            "reviewed_at": "2026-01-31T12:00:00Z",
            "findings": [],
        }

    async def test_signed_review_identity_is_validated_and_persisted(self):
        with patch.dict("os.environ", {"CODEGUARD_REVIEW_INGEST_SECRET": self.secret}):
            with patch.object(
                github_review_ingest,
                "record_github_review_findings",
                return_value=0,
            ) as record:
                result = await github_review_ingest.ingest_review_findings(
                    _request(self.payload, self.secret)
                )

        self.assertEqual(result, {"stored_findings": 0})
        record.assert_called_once()
        self.assertEqual(record.call_args.kwargs["repository_id"], "101")
        self.assertEqual(record.call_args.kwargs["pull_number"], 5)

    async def test_invalid_signature_is_rejected(self):
        request = _request(self.payload, self.secret)
        scope = request.scope
        scope["headers"] = [
            (b"content-type", b"application/json"),
            (b"x-codeguard-signature", b"sha256=invalid"),
        ]
        request = Request(scope, request._receive)
        with patch.dict("os.environ", {"CODEGUARD_REVIEW_INGEST_SECRET": self.secret}):
            with self.assertRaises(HTTPException) as error:
                await github_review_ingest.ingest_review_findings(request)

        self.assertEqual(error.exception.status_code, 401)

    async def test_missing_trusted_commit_metadata_is_rejected(self):
        payload = {**self.payload, "head_sha": "not-a-sha"}
        with patch.dict("os.environ", {"CODEGUARD_REVIEW_INGEST_SECRET": self.secret}):
            with self.assertRaises(HTTPException) as error:
                await github_review_ingest.ingest_review_findings(
                    _request(payload, self.secret)
                )

        self.assertEqual(error.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
