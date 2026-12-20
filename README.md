# CodeGuard AI

> An AI-powered Code Review Agent that combines deterministic static analysis with LLM-based reasoning (Groq primary, Gemini fallback), verified auto-fix proposals, role-based access control, and team-specific memory to deliver consistent, context-aware code reviews.

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115.12-green?logo=fastapi)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18.3.1-blue?logo=react)](https://reactjs.org)
[![Firebase](https://img.shields.io/badge/Firebase-Firestore%20%2B%20Auth-orange?logo=firebase)](https://firebase.google.com)
[![Groq](https://img.shields.io/badge/AI-Groq%20%2B%20Gemini-purple)](https://groq.com)
[![GitHub Actions](https://img.shields.io/badge/CI-GitHub%20Actions-black?logo=github-actions)](.github/workflows)

---

## Requirements Traceability Matrix (42 Points)

| ID | Requirement | Points | Milestone | Status | Key Evidence in Repository |
|---|---|---:|---|---|---|
| **R1** | GitHub pull-request review bot | 10 | MC-2 | Implemented | `.github/workflows/codeguard-pr-review.yml`, `.github/workflows/pr-review.yml`, `backend/scripts/github_pr_runner.py`, `backend/app/github_integration/pr_reviewer.py` |
| **R2** | Measured bug detection and low noise | 9 | MC-2 | Implemented | `backend/benchmarks/manifest.json` (60 samples: 30 buggy, 30 clean), `backend/scripts/run_benchmark.py`, `backend/reports/r2-benchmark.md` |
| **R3** | Auto-fix suggestions verified by tests | 7 | MC-3 | Implemented | `backend/app/services/auto_fix_service.py`, `backend/app/routers/fix.py`, `frontend/src/pages/AutoFix.jsx`, `frontend/src/pages/Dashboard.jsx` |
| **R4** | Role-based access and protection of source code and tokens | 7 | MC-3 | Implemented | `backend/app/auth.py`, `backend/app/main.py` (`RateLimitMiddleware` + audit logging), `backend/app/routers/audit.py`, `frontend/src/pages/AdminAuditLogs.jsx`, `firestore.rules` |
| **R5** | Telugu and Hindi support and accessible dashboard for student developers | 5 | MC-4 | Planned / Documented | See [R5 Status & Roadmap](#r5-telugu--hindi-support-and-accessibility-mc-4) below |
| **NFR** | Performance, automated tests and one-command setup | 4 | MC-4 | Implemented | `backend/tests/` (26 test modules), `frontend/test/` (13 test files), `backend/requirements.txt`, `frontend/package.json` |

---

## Table of Contents

- [Screenshots](#screenshots)
- [Architecture Overview](#architecture-overview)
- [R1: GitHub Pull-Request Review Bot (MC-2)](#r1-github-pull-request-review-bot-mc-2)
- [R2: Measured Bug Detection & Low Noise Benchmark (MC-2)](#r2-measured-bug-detection--low-noise-benchmark-mc-2)
- [R3: Auto-Fix Suggestions Verified by Tests & Quality Dashboard (MC-3)](#r3-auto-fix-suggestions-verified-by-tests--quality-dashboard-mc-3)
- [R4: Role-Based Access Control, Rate Limiting & Audit Trail (MC-3)](#r4-role-based-access-control-rate-limiting--audit-trail-mc-3)
- [R5: Telugu & Hindi Support and Accessibility (MC-4)](#r5-telugu--hindi-support-and-accessibility-mc-4)
- [NFR: Performance, Automated Tests & Setup (MC-4)](#nfr-performance-automated-tests--setup-mc-4)
- [Environment Configuration](#environment-configuration)
- [Repository Structure](#repository-structure)

---

## Screenshots

| Login | Dashboard |
|---|---|
| ![Login Page](screenshots/loginpage.jpeg) | ![Dashboard](screenshots/dashboard.jpeg) |

| Code Review Input | Review Results |
|---|---|
| ![Code Review](screenshots/review.jpeg) | ![Review Results](screenshots/review_results.jpeg) |

| AI Auto-Fix | Review History |
|---|---|
| ![AI Auto-Fix](screenshots/autofix.jpeg) | ![Review History](screenshots/review_history.jpeg) |

| Team Standards | Recently Deleted |
|---|---|
| ![Team Standards](screenshots/team_standards.jpeg) | ![Recently Deleted](screenshots/recently_deleted.jpeg) |

---

## Architecture Overview

- **Backend:** FastAPI (`0.115.12`), Uvicorn (`0.34.2`), Python `3.11+`
- **Static Analyzers:** Python AST, `pylint==3.3.7`, `bandit==1.8.3`, `tree-sitter-language-pack==0.13.0` (with semantic/value-tracking analyzers for Python, JavaScript, and C++)
- **AI Providers:** Groq (`groq==0.30.0`, primary) with automatic Google Gemini fallback (`google-genai==3.9.0`)
- **Database & Auth:** Firebase Authentication + Cloud Firestore (`firebase-admin==6.7.0`, `google-cloud-storage==3.15.0`)
- **Frontend:** React `18.3.1`, Vite `5.4.10`, React Router `7.18.4`, Bootstrap `5.3.8`, `highlight.js`, `diff`, `lucide-react`

---

## R1: GitHub Pull-Request Review Bot (MC-2)

Automated PR review runs on every pull request event (`opened`, `synchronize`, `reopened`, `ready_for_review`) and via manual `workflow_dispatch`:

- **GitHub Actions Workflows:**
  - `.github/workflows/codeguard-pr-review.yml` — Checks out trusted base code, sets up Python 3.11, installs `backend/requirements.txt`, and runs `backend/scripts/github_pr_runner.py`.
  - `.github/workflows/pr-review.yml` — Runs `python -m app.github_integration.pr_reviewer` using Python 3.12.
- **Line-level comments & summary:** Parses unified diffs (`backend/app/services/github_diff.py`), runs static + AI analysis (`backend/app/services/github_pr_review.py`), posts inline comments on exact lines with severity and explanation via `backend/app/services/github_api.py`, and posts an overall review summary with the deterministic `0–100` quality score (`backend/app/services/quality_score.py`).
- **Multi-language support:** Includes dedicated analyzers in `backend/app/analyzers/` for **Python** (`python_analyzer.py`), **JavaScript** (`javascript_analyzer.py`), **C++** (`cpp_analyzer.py`), and tree-sitter/generic language analysis (`language_analyzer.py`, `security_analyzer.py`, `tree_sitter_semantic_analyzer.py`).

### Demo Steps (R1)
1. Open a pull request containing Python or JavaScript changes in a connected GitHub repository with `GROQ_API_KEY` / `GEMINI_API_KEY` configured in Actions secrets.
2. GitHub Actions automatically triggers **CodeGuard AI - Pull Request Review**.
3. Inspect the PR diff for inline review comments (with severity and explanation) and the summary comment containing the overall quality score.

---

## R2: Measured Bug Detection & Low Noise Benchmark (MC-2)

Measured evaluation is implemented using `backend/scripts/run_benchmark.py` against `backend/benchmarks/manifest.json` and recorded in `backend/reports/r2-benchmark.md` (with raw output in `backend/reports/r2-benchmark.json`).

- **Dataset:** 60 samples (**30 buggy**, **30 clean**), SHA-256: `21eae7fd6af2e71fa4074247cc13a3193e834f34be49c5318f9983be2e06f346`
- **Generated (UTC):** `2026-12-19T15:57:19.625590+00:00`
- **Benchmark source execution:** disabled (safe static + AI evaluation)

### Comparison Table: AI + Static vs Static Analysis Only

| Approach | TP | FP | TN | FN | Detection Rate | False-Positive Rate | Target Status |
|---|---:|---:|---:|---:|---:|---:|---|
| **Static analysis only** | 21 | 2 | 28 | 9 | **70.0%** | **6.7%** | Met (`>= 70%` DR, `<= 25%` FPR) |
| **AI + static (static fallback retained)** | 26 | 2 | 28 | 4 | **86.7%** | **6.7%** | `inconclusive_partial_ai_availability` (50/60 AI available) |

### AI Availability & Hallucination (Line-Reference) Audit

- **AI availability:** 50 available, 10 unavailable (unavailable samples are excluded from AI-only metrics and never counted as AI detections; static findings are retained as fallback).
- **AI-only (on available samples):** `TP=5, FP=0, TN=27, FN=18` (21.7% detection, **0.0% false-positive rate**).
- **Line-reference audit (existing, nonblank source lines):** **6 / 6 (100.0%)** valid; `0` invalid line values, `0` out-of-range lines, `0` blank source lines.

### Re-running the Benchmark
```bash
cd backend
python scripts/run_benchmark.py
```

---

## R3: Auto-Fix Suggestions Verified by Tests & Quality Dashboard (MC-3)

- **Auto-Fix Workflow:** Implemented in `backend/app/services/auto_fix_service.py` and `backend/app/routers/fix.py` (with UI in `frontend/src/pages/AutoFix.jsx` and diff comparison in `frontend/src/components/CodeComparison.jsx`).
- **Validation Gate:** AI-generated patches are independently re-analyzed and validated before being offered for download or applied; users can inspect side-by-side diffs, explicitly accept a fix, or revert the latest accepted change. Supports both single-file uploads and full project folder/ZIP uploads (`backend/app/services/project_upload_service.py`).
- **Live Quality Dashboard:** `backend/app/routers/dashboard.py` (`GET /api/dashboard`) reads live Firestore data via `project_cloud_service.get_quality_dashboard_summary(user_id)` and `get_dashboard_stats(user_id)` — returning total reviews, average quality score, issue severity breakdowns (`critical`, `warning`, `info`), accepted/rejected feedback counts, and recent reviews (`frontend/src/pages/Dashboard.jsx`).

---

## R4: Role-Based Access Control, Rate Limiting & Audit Trail (MC-3)

- **Authentication & RBAC (`backend/app/auth.py`):**
  - Verifies Firebase ID tokens with revocation checking (`firebase_auth.verify_id_token(..., check_revoked=True)`).
  - `require_authenticated_user` returns `401` for missing/invalid tokens.
  - `require_role(*allowed_roles)` inspects the token's `role` claim and returns **`403`** when a user lacks permission.
  - Dashboard ownership is strictly enforced (`user_id != authenticated_user` returns **`403`**).
  - Admin-only audit endpoint (`GET /api/audit-logs` in `backend/app/routers/audit.py`) is protected by `Depends(require_role("admin"))` and surfaced in `frontend/src/pages/AdminAuditLogs.jsx`.
- **Rate Limiting (`RateLimitMiddleware` in `backend/app/main.py`):**
  - Sliding 60-second window per `(client_ip, category)` for `POST`, `PUT`, `PATCH`, `DELETE`.
  - **AI endpoints** (`/api/analyze`, `/api/review`, `/api/evaluation/run`, `/api/fix/*` excluding project uploads): **10 requests / 60s**.
  - **Other write endpoints:** **60 requests / 60s**.
  - Exceeding the limit returns HTTP **`429`** with a `Retry-After` header.
- **Audit Logging:**
  - Every successful (`status_code < 400`) authenticated write request logs `(user_id, action, path)` asynchronously to Firestore via `create_audit_log(...)`.
- **Secrets & Data Protection:**
  - Passwords are managed securely via Firebase Authentication (never stored in plaintext).
  - API keys and service account credentials are loaded strictly from `.env` (`load_dotenv()` in `backend/app/main.py`; templates in `backend/.env.example` and `frontend/.env.example`).
  - Access control rules for Firestore and Cloud Storage are defined in `firestore.rules` and `storage.rules`.

---

## R5: Telugu & Hindi Support and Accessibility (MC-4)

- **Current state:** The React frontend currently ships in English with responsive Bootstrap 5 layouts (`frontend/src/styles/`), color-coded severity badges/icons (`lucide-react`, `bootstrap-icons`), and beginner-friendly plain-language explanation toggles in code reviews.
- **Target MC-4 additions (not yet implemented in this branch):**
  - `i18next` multi-language switcher (English, Telugu `te-IN`, Hindi `hi-IN`) with no hard-coded English on main screens.
  - Web Speech API voice cues (`te-IN`, `hi-IN`) alongside visual icons/colours.
  - Mobile-width (`360px`) audit and Lighthouse Accessibility check (`>= 90`).
  - Replayable first-run onboarding guide (max 5 steps).

---

## NFR: Performance, Automated Tests & Setup (MC-4)

### Automated Test Suites

- **Backend (`backend/tests/`):** 26 `pytest`/unit test modules covering analyzers (`test_abstract_value.py`, `test_cpp_analysis.py`, `test_generic_analysis.py`, `test_language_matrix.py`, `test_tree_sitter_value_tracker.py`), AI review & safety (`test_ai_reviewer.py`, `test_review_safety.py`, `test_benchmark.py`), auto-fix & rate limiting (`test_auto_fix_bulk_route.py`, `test_auto_fix_rate_limit.py`, `test_auto_fix_review_bulk.py`, `test_auto_fix_targeting.py`), scoring & persistence (`test_quality_score.py`, `test_dashboard_persistence.py`, `test_review_persistence.py`, `test_review_pagination.py`, `test_review_delete.py`, `test_review_restore.py`), project uploads, and team standards.
- **Frontend (`frontend/test/`):** 13 Node test runner files (`node --test`) covering review state, auto-fix results, code comparison, dashboard/project history/standards services, quality score presentation, and recently deleted state.

### Quick Start Setup

#### 1. Backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # Fill in GROQ_API_KEY, GEMINI_API_KEY, and Firebase credentials
uvicorn app.main:app --reload --port 8000
```

#### 2. Frontend
```bash
cd frontend
npm install
cp .env.example .env        # Fill in Firebase web config and API base URL
npm run dev
```

#### 3. Run Tests & Lint
```bash
# Backend tests
cd backend && pytest

# Frontend tests & lint
cd frontend && npm test && npm run lint
```

---

## Environment Configuration

Copy the example templates and populate them locally (never commit `.env` files):

- `backend/.env.example` — `GROQ_API_KEY`, `GEMINI_API_KEY`, Firebase Admin credentials (`FIREBASE_SERVICE_ACCOUNT_PATH` or `FIREBASE_PROJECT_ID` / `FIREBASE_CLIENT_EMAIL` / `FIREBASE_PRIVATE_KEY`), optional `GITHUB_TOKEN`.
- `frontend/.env.example` — Firebase client SDK keys and backend API URL.

---

## Repository Structure

```text
codereviewagent-main/
├── .github/workflows/
│   ├── codeguard-pr-review.yml     # Automated PR review workflow (R1)
│   └── pr-review.yml               # Alternative PR review workflow (R1)
├── backend/
│   ├── app/
│   │   ├── analyzers/              # Python, JS, C++, security & tree-sitter analyzers
│   │   ├── github_integration/     # PR reviewer entry point (R1)
│   │   ├── routers/                # API routers (review, fix, dashboard, audit, etc.)
│   │   ├── services/               # AI reviewer, auto-fix, quality score, Firebase
│   │   ├── auth.py                 # Firebase JWT verification & RBAC (R4)
│   │   └── main.py                 # FastAPI app, RateLimitMiddleware, audit logging (R4)
│   ├── benchmarks/                 # R2 60-sample benchmark manifest (30 buggy, 30 clean)
│   ├── reports/                    # Generated R2 benchmark reports (.md & .json)
│   ├── scripts/                    # PR runner, benchmark runner, cleanup scripts
│   ├── tests/                      # 26 backend automated test files
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/             # Layout, ProtectedRoute, CodeComparison, Logo
│   │   ├── context/                # AuthContext
│   │   ├── pages/                  # Dashboard, CodeReview, AutoFix, AdminAuditLogs, etc.
│   │   ├── services/               # API & Firebase services
│   │   └── utils/                  # State & formatting helpers
│   ├── test/                       # 13 frontend automated test files
│   ├── .env.example
│   └── package.json
├── screenshots/                    # UI screenshots
├── firebase.json
├── firestore.indexes.json
├── firestore.rules
└── storage.rules
```
