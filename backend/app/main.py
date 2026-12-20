from dotenv import load_dotenv
load_dotenv()  # load .env before any other import that reads env vars

import asyncio
import logging
import time
from collections import defaultdict, deque
from threading import Lock
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from firebase_admin import auth as firebase_auth
from starlette.middleware.base import BaseHTTPMiddleware

from app.auth import require_authenticated_user
from app.routers import projects, reviews, feedback, standards, analyze, review, fix, dashboard, evaluation, audit
from app.services.ai_reviewer import test_gemini_connection, test_groq_connection
from app.services.firebase_service import firebase_health_check, create_audit_log
from app.services.project_upload_service import cleanup_expired_uploads

logger = logging.getLogger(__name__)


class RateLimitMiddleware(BaseHTTPMiddleware):
    WINDOW_SECONDS = 60

    def __init__(self, app):
        super().__init__(app)
        self.requests = defaultdict(deque)
        self.lock = Lock()

    async def dispatch(self, request: Request, call_next):
        if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        path = request.url.path

        ai_endpoints = {
            "/api/analyze",
            "/api/review",
            "/api/evaluation/run",
        }

        is_ai_endpoint = (
            path in ai_endpoints
            or (
               path.startswith("/api/fix/")
               and not path.startswith("/api/fix/project-uploads")
            )
       )
        limit = 10 if is_ai_endpoint else 60
        category = "ai" if is_ai_endpoint else "write"
        key = (client_ip, category)

        now = time.monotonic()

        with self.lock:
            timestamps = self.requests[key]

            while timestamps and now - timestamps[0] >= self.WINDOW_SECONDS:
                timestamps.popleft()

            if len(timestamps) >= limit:
                retry_after = max(
                    1,
                    int(self.WINDOW_SECONDS - (now - timestamps[0])) + 1,
                )
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "Too many requests. Please try again later."
                    },
                    headers={"Retry-After": str(retry_after)},
                )

            timestamps.append(now)

        response = await call_next(request)

        if response.status_code < 400:
            authorization = request.headers.get("Authorization", "")

            if authorization.startswith("Bearer "):
                try:
                    token = authorization.split(" ", 1)[1]
                    decoded = await asyncio.to_thread(
                        firebase_auth.verify_id_token,
                        token,
                        check_revoked=True,
                    )

                    user_id = decoded.get("uid")

                    if user_id:
                        await asyncio.to_thread(
                            create_audit_log,
                            user_id,
                            f"{request.method} {path}",
                            path,
                        )

                except Exception:
                    logger.error("Audit logging failed; audit event could not be stored.")
        return response




async def _cleanup_project_uploads() -> None:
    while True:
        try:
            await asyncio.to_thread(cleanup_expired_uploads)
        except (OSError, RuntimeError):
            logger.exception("Could not clean up expired project uploads.")
        await asyncio.sleep(60 * 60)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    cleanup_task = asyncio.create_task(_cleanup_project_uploads())
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Code Review Agent API",
    description="AI-powered code review with team memory",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(RateLimitMiddleware)

# Allow requests from the React dev server (ports 3000 and 3001)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:3001",
        "http://localhost:5173",
        "https://codereviewagent-beta.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
app.include_router(projects.router)
app.include_router(reviews.router)
app.include_router(feedback.router)
app.include_router(standards.router)
app.include_router(analyze.router)
app.include_router(review.router)
app.include_router(fix.router)
app.include_router(dashboard.router)
app.include_router(evaluation.router)
app.include_router(audit.router)



# Health
@app.get("/api/health", tags=["health"])
def health_check():
    return {
        "status": "ok",
        "message": "Code Review Agent backend is running",
    }


# Groq connection test
@app.get("/api/groq-test", tags=["health"])
def groq_test(_: str = Depends(require_authenticated_user)):
    """Verify the Groq API key and connection. Safe to call - never returns the key."""
    return test_groq_connection()


# Firebase / Firestore health check
# Gemini connection test
@app.get("/api/gemini-test", tags=["health"])
def gemini_test(_: str = Depends(require_authenticated_user)):
    """Verify Gemini API key and configured review model without exposing secrets."""
    return test_gemini_connection()

@app.get("/api/firebase/health", tags=["health"])
def firebase_health(_: str = Depends(require_authenticated_user)):
    """
    Verify Firebase Admin SDK and Firestore connection.
    Writes + reads + deletes a test document in 'firebase_connection_test'.
    Never exposes service-account credentials.
    """
    return firebase_health_check()
