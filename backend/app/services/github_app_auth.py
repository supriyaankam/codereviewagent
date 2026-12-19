"""Short-lived, permission-scoped GitHub App installation tokens."""

from __future__ import annotations

import base64
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.services.github_api import API_VERSION, GITHUB_API_BASE


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _app_jwt(app_id: str, private_key_pem: str, now: int) -> str:
    header = _base64url(b'{"alg":"RS256","typ":"JWT"}')
    claims = _base64url(json.dumps({
        "iss": app_id,
        "iat": now - 60,
        "exp": now + 540,
    }, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{header}.{claims}".encode("ascii")
    key = serialization.load_pem_private_key(
        private_key_pem.replace("\\n", "\n").encode("utf-8"),
        password=None,
    )
    signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_base64url(signature)}"


def get_installation_token(
    permissions: dict[str, str],
    repository_ids: list[int],
    *,
    now: int | None = None,
) -> str:
    app_id = os.getenv("CODEGUARD_GITHUB_APP_ID", "").strip()
    installation_id = os.getenv("CODEGUARD_GITHUB_APP_INSTALLATION_ID", "").strip()
    private_key = os.getenv("CODEGUARD_GITHUB_APP_PRIVATE_KEY", "").strip()
    if not app_id or not installation_id or not private_key:
        raise RuntimeError("GitHub App credentials are not configured.")

    jwt = _app_jwt(app_id, private_key, now if now is not None else int(time.time()))
    if not repository_ids or any(
        isinstance(repository_id, bool) or not isinstance(repository_id, int)
        or repository_id <= 0
        for repository_id in repository_ids
    ):
        raise ValueError("At least one valid repository ID is required.")

    request = Request(
        f"{GITHUB_API_BASE}/app/installations/{installation_id}/access_tokens",
        data=json.dumps({
            "repository_ids": repository_ids,
            "permissions": permissions,
        }).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {jwt}",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "CodeGuard-AI",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            data: Any = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"GitHub App token request failed with HTTP {exc.code}.") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError("GitHub App token request could not reach GitHub.") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("GitHub App token endpoint returned invalid JSON.") from exc
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token.strip():
        raise RuntimeError("GitHub App token endpoint returned no token.")
    return token
