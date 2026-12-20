
import json
import unittest
from email.message import Message
from io import BytesIO
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from app.services.github_api import GitHubAPIError, GitHubClient


class GitHubAPIRateLimitTests(unittest.TestCase):

    def setUp(self):
        self.client = GitHubClient(token="test-token")

    def make_rate_limit_error(self):
        headers = Message()
        headers["X-GitHub-Request-Id"] = "TEST123"
        headers["Retry-After"] = "1"

        body = json.dumps({
            "message": (
                "You have exceeded a secondary rate limit. "
                "Please retry your request later."
            )
        }).encode("utf-8")

        return HTTPError(
            "https://api.github.com/test",
            403,
            "Forbidden",
            headers,
            BytesIO(body),
        )

    def test_secondary_rate_limit_retries_successfully(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = (
            b'{"success": true}'
        )

        with (
            patch(
                "app.services.github_api.urlopen",
                side_effect=[
                    self.make_rate_limit_error(),
                    response,
                ],
            ) as mock_urlopen,
            patch(
                "app.services.github_api.time.sleep"
            ) as mock_sleep,
        ):
            result = self.client._request(
                "POST",
                "/test",
                {"value": "example"},
            )

        self.assertEqual(result, {"success": True})
        self.assertEqual(mock_urlopen.call_count, 2)
        mock_sleep.assert_called_once_with(1)

    def test_ordinary_403_is_not_retried(self):
        headers = Message()
        headers["X-GitHub-Request-Id"] = "PERMISSION123"

        body = json.dumps({
            "message": "Resource not accessible by integration."
        }).encode("utf-8")

        permission_error = HTTPError(
            "https://api.github.com/test",
            403,
            "Forbidden",
            headers,
            BytesIO(body),
        )

        with (
            patch(
                "app.services.github_api.urlopen",
                side_effect=permission_error,
            ) as mock_urlopen,
            patch(
                "app.services.github_api.time.sleep"
            ) as mock_sleep,
        ):
            with self.assertRaisesRegex(
                GitHubAPIError,
                "Resource not accessible by integration",
            ):
                self.client._request("POST", "/test", {"value": "example"})

        self.assertEqual(mock_urlopen.call_count, 1)
        mock_sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
