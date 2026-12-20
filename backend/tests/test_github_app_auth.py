import json
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services.github_app_auth import get_installation_token


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self):
        return b'{"token":"short-lived-installation-token"}'


class GitHubAppAuthTests(unittest.TestCase):
    def setUp(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_key = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")

    def test_requests_token_with_only_configured_repository_and_permissions(self):
        environment = {
            "CODEGUARD_GITHUB_APP_ID": "12345",
            "CODEGUARD_GITHUB_APP_INSTALLATION_ID": "67890",
            "CODEGUARD_GITHUB_APP_PRIVATE_KEY": self.private_key,
        }
        with patch.dict("os.environ", environment):
            with patch("app.services.github_app_auth.urlopen", return_value=_Response()) as urlopen:
                token = get_installation_token(
                    {"metadata": "read"},
                    [987654],
                    now=1_700_000_000,
                )

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(token, "short-lived-installation-token")
        self.assertEqual(payload, {
            "repository_ids": [987654],
            "permissions": {"metadata": "read"},
        })
        self.assertTrue(request.get_header("Authorization").startswith("Bearer "))

    def test_rejects_empty_repository_scope_before_requesting_a_token(self):
        with patch.dict("os.environ", {
            "CODEGUARD_GITHUB_APP_ID": "12345",
            "CODEGUARD_GITHUB_APP_INSTALLATION_ID": "67890",
            "CODEGUARD_GITHUB_APP_PRIVATE_KEY": self.private_key,
        }):
            with patch("app.services.github_app_auth.urlopen") as urlopen:
                with self.assertRaisesRegex(ValueError, "repository ID"):
                    get_installation_token({"metadata": "read"}, [])

        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
