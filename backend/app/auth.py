"""Authentication dependencies for Firebase-protected API routes."""

from fastapi import Depends, HTTPException
from firebase_admin import auth as firebase_auth
from firebase_admin.exceptions import FirebaseError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer_scheme = HTTPBearer(auto_error=False)


async def require_authenticated_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Sign in to access this resource."
        )

    try:
        decoded_token = firebase_auth.verify_id_token(
            credentials.credentials,
            check_revoked=True
        )
    except (FirebaseError, ValueError):
        raise HTTPException(
            status_code=401,
            detail="Your session is invalid or expired. Sign in again."
        )

    user_id = decoded_token.get("uid")

    if not isinstance(user_id, str) or not user_id:
        raise HTTPException(
            status_code=401,
            detail="Your session is invalid. Sign in again."
        )

    return user_id
def require_role(*allowed_roles: str):
    async def role_checker(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    ) -> str:
        if credentials is None:
            raise HTTPException(
                status_code=401,
                detail="Authentication required."
            )

        try:
            decoded_token = firebase_auth.verify_id_token(
                credentials.credentials,
                check_revoked=True
            )
        except (FirebaseError, ValueError):
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired session."
            )

        user_id = decoded_token.get("uid")
        user_role = decoded_token.get("role")

        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid user.")

        if user_role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to perform this action."
            )

        return user_id

    return role_checker
