# 🤖 CodeGuard AI

An AI-powered Code Review Agent that learns from a team's previous code reviews and uses **personalized, consistent, and context-aware** code review feedback.

[![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-green?logo=fastapi)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18-blue?logo=react)](https://react.dev)
[![Firebase](https://img.shields.io/badge/Firebase-Firestore%20%2B%20Auth-orange?logo=firebase)](https://firebase.google.com)
[![AI](https://img.shields.io/badge/AI-Groq%20%2B%20Gemini-purple)](https://groq.com)

---

## 📸 Screenshots

### 🔐 Login

![Login Page](screenshots/loginpage.jpeg)

### 📊 Dashboard

Real-time statistics from Firestore, including total reviews, issues found, critical issues, accepted/rejected suggestions, and recent review history.

![Dashboard](screenshots/dashboard.jpeg)

### 🔍 Code Review

Paste code, select a language and project name, then click **Review Code** to get AI-powered analysis.

![Code Review](screenshots/review.jpeg)

### 📋 Review Results

Structured results with severity badges (Critical, Warning, Info), source tool labels (AST/Pylint/Bandit/AI), line numbers, explanations, and suggested fixes.

![Review Results](screenshots/review_results.jpeg)

### 🔧 AI Auto-Fix

AI-generated code proposals are shown for review and independently re-analyzed. A changed single-file proposal can be downloaded only after validation passes and the user explicitly accepts it.

![AI Auto-Fix](screenshots/autofix.jpeg)

### 📁 Upload Project

Upload a single file for the existing Auto-Fix flow, or upload a folder/ZIP as a project. Project uploads preserve relative paths and support analysis, scoring, per-finding fix proposals, explicit application, and reverting the latest accepted change.

### 📜 Review History

Complete history of past reviews with project name, language, risk level, issue count, status, date, and AI summary.

![Review History](screenshots/review_history.jpeg)

---

## ✨ Features

- **🔍 AI Code Review:** Groq is the primary provider, with Gemini fallback for eligible provider failures. Reviews include team standards and past-review context. AI-only findings include confidence labels.
- **🛠 Static Analysis:** Python AST, Pylint, and Bandit, plus parser-backed syntax and literal-credential checks for other bundled languages.
- **📈 Quality Score:** A deterministic 0–100 score with category breakdown, findings, and measurable Python complexity.
- **👨‍🎓 Beginner Explanations:** Toggle between concise technical findings and plain-language explanations.
- **🔧 AI Fix Proposals:** Generate a proposal for an individual finding, compare it with the current source, and explicitly apply it to the editor.
- **🔧 AI Auto-Fix:** Existing upload/manual correction workflow remains available. Fixed code downloads require successful validation and explicit user acceptance.
- **📁 Project Upload:** Upload individual files, ZIP archives, or nested project folders using chunked uploads.
- **🏷 Team Standards:** Define team-specific coding rules that the AI checks against.
- **🧠 Memory Layer:** Hindsight stores accepted/rejected feedback so future reviews can reflect team preferences.
- **👍 Human Feedback:** Accept, Reject, or Modify AI suggestions with reasons.
- **📊 Live Dashboard:** Firestore-backed statistics updated after reviews.
- **📜 Review History:** Persistent history of reviews across sessions.
- **🔐 Authentication:** Firebase Email/Password and Google sign-in.

### Review behavior and quality score

Python submissions use Python AST, Pylint, Bandit, and syntax-tree-based literal credential checks.

JavaScript/JSX, TypeScript/TSX, Java, C#, Go, Ruby, PHP, C, C++, Rust, Kotlin, and Swift receive Tree-sitter syntax validation, literal credential checks, and enabled team-standard checks.

JavaScript also receives conservative checks for likely undefined names, assignment in `if`/`while` conditions, inclusive array-length loop bounds, selected accumulator overwrites, and direct property access on `null`. These checks are not a general type or control-flow analysis.

C, C#, Go, Java, Kotlin, Rust, and Swift also receive straight-line local unused-assignment checks. Functions involving control flow, closures, or side-effecting expressions are conservatively skipped for this rule.

For C, C#, Go, Java, Kotlin, and Rust, simple `if`/`else` paths merge initialization state conservatively. Matching known numeric values are merged only for C, Go, and Java, where built-in arithmetic cannot be overloaded. Nested and unsupported control flow is not assumed to be safe.

Other non-Python languages do not provide general undefined-name, semantic, lint, or vulnerability analysis; Groq AI review supplements them.

Manual Code Review submissions are checked using Tree-sitter parsers and conservative language signals before analysis. Clear selected-versus-detected mismatches are rejected; ambiguous JavaScript/TypeScript and C/C++ snippets require confirmation. Syntax errors alone are not treated as evidence of a language mismatch.

The `Other` option remains available for AI-only review, without a quality score when no supported static analyzer is available.

AI-reported line locations and explicitly named symbols are checked against the submitted source, and AI-only findings retain confidence labels.

The AI receives at most the first 12,000 characters for review; static checks inspect the full submitted source up to 100,000 characters.

Individual finding fixes send a bounded, location-targeted source region plus relevant context (14,000 characters by default), rather than the whole large file. Python regions prefer complete function, class, or statement boundaries; other parser-supported languages prefer a complete syntax-tree statement or declaration.

Proposed fixes are re-analyzed, and a fix is not marked verified when the available analyzer cannot check its finding type. Whole-file/manual conversion requests remain limited to the original 14,000-character service limit.

**Submitted code is never executed.**

The quality score starts at 100 and subtracts:

| Finding severity | Deduction |
|---|---:|
| Critical | 20 |
| Error | 12 |
| Warning | 5 |
| Info | 1 |

Static and AI duplicates are counted once within each file; lower-confidence AI-only suggestions are excluded.

Python function cyclomatic complexity above 10 adds 2 points per step, capped at 30 per file, without double-counting complexity findings.

The project score aggregates these per-file penalties and clamps the result to 0–100.

A manual Code Review score is unavailable when language validation rejects a submission, static analysis fails, or no supported static analyzer is available.

The project score includes only analyzed files; its coverage and failed/skipped file counts are shown. It is a review aid, not a guarantee that code is bug-free. Complexity is reported as unavailable for other languages and invalid Python.

### Large project folder uploads

The Auto-Fix page can select a folder (in browsers that support directory selection) and upload its files sequentially in 16 MiB chunks, or upload a ZIP archive.

Supported ZIP limits:

- 500 MiB compressed archive.
- 500 MiB extracted source content.
- 20 MiB per source file.

The backend writes uploads to temporary disk storage, preserves relative paths, verifies folder chunks with SHA-256, and binds project sessions to the authenticated Firebase user.

Interrupted folder uploads can resume by selecting the same folder again in the same browser profile.

Folder uploads default to a 4 GiB aggregate limit. This is a configured ceiling, not a guarantee that a hosting environment has enough capacity.

After upload, the file list marks unsupported extensions, hidden/dependency/generated paths, binary content, and source files over 20 MiB as skipped by default.

Users may select up to 200 supported files; analysis is sent in sequential requests of at most 20 files and 64 MiB of source content. Larger selections are split into bounded requests.

Static analysis checks each selected file. AI review is issued one file at a time and uses at most the first 12,000 characters, with no full-project prompt. Unselected files are not sent to the AI provider.

Each finding has a **Fix this issue** action. It generates a proposal for a bounded source region, which the user must review and explicitly apply.

Python fixes prefer the complete containing function/class and fall back to a smaller AST statement only when needed. The proposal is mapped back using an exact source snapshot and applied only after the source hash and patch region are verified.

Unsupported or failed static validation requires explicit approval.

Applied fixes update only the temporary uploaded project copy, create a backup, and can be restored.

The default source-plus-context budget per finding-level fix is 14,000 characters and can be lowered with `AUTOFIX_MAX_CONTEXT_CHARS`.

The legacy single-file/ZIP Auto-Fix endpoint accepts 50 MiB single files and 500 MiB ZIP archives (500 MiB total extracted source; 20 MiB per source entry). It returns reviewable proposals only and does not provide direct ZIP downloads.

On the Code Review page, the individual **Suggest a fix for this finding** action also uses location-targeted source extraction for large files. The separate whole-file **Fix Code** / conversion action and legacy single-file Auto-Fix request retain the 14,000-character limit.

Finding-level AutoFix sends one Groq request for the selected finding; it does not issue a separate fix request for every finding.

On eligible Groq provider failures, it makes one Gemini backup request when `GEMINI_API_KEY` is configured. Invalid requests and local programming errors do not trigger failover. If both providers fail, the original source is preserved. The Groq SDK's implicit retries are disabled for AutoFix requests.

### Environment configuration

Configure these values in `backend/.env` (also listed in [`backend/.env.example`](backend/.env.example)).

| Setting | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | unset | Primary AI provider key |
| `GEMINI_API_KEY` | unset | Secondary AI provider key |
| `GEMINI_REVIEW_MODEL` | `gemini-3.5-flash-lite` | Gemini model used for AI Code Review |
| `GEMINI_AUTOFIX_MODEL` | `gemini-3.5-flash-lite` | Gemini model used for Auto-Fix fallback |
| `MAX_PROJECT_UPLOAD_BYTES` | `4294967296` | Aggregate folder upload limit in bytes |
| `PROJECT_UPLOAD_CHUNK_BYTES` | `16777216` | Chunk size; maximum 16 MiB |
| `PROJECT_UPLOAD_TTL_HOURS` | `24` | Expiration for uploaded projects and incomplete sessions |
| `PROJECT_UPLOAD_TEMP_DIR` | OS temporary directory | Optional upload storage path or mounted volume |
| `PROJECT_UPLOAD_SKIP_DIRS` | empty | Additional comma-separated directory names to skip |
| `PROJECT_MAX_ANALYSIS_FILES` | `200` | Maximum selected files per analysis pass |
| `PROJECT_MAX_ANALYSIS_REQUEST_FILES` | `20` | Maximum files per API request |
| `PROJECT_MAX_ANALYSIS_BATCH_BYTES` | `67108864` | Maximum source bytes per request |
| `PROJECT_MAX_ANALYSIS_FILE_BYTES` | `20971520` | Maximum source file size to analyze |
| `AUTOFIX_MAX_CONTEXT_CHARS` | `14000` | Maximum targeted source region plus context for a finding-level AI fix |
| `CODEGUARD_GITHUB_APP_ID` | unset | CodeGuard GitHub App ID |
| `CODEGUARD_GITHUB_APP_INSTALLATION_ID` | unset | Installation ID for the CodeGuard-only repository |
| `CODEGUARD_GITHUB_APP_PRIVATE_KEY` | unset | GitHub App private key |
| `CODEGUARD_GITHUB_APP_REPOSITORY_ID` | unset | Numeric repository ID |
| `CODEGUARD_REVIEW_INGEST_SECRET` | unset | HMAC secret for trusted PR-review finding ingestion |
| `CODEGUARD_VERIFICATION_SECRET` | unset | HMAC secret for the isolated CI result reporter |

Groq remains the primary provider. Gemini is only attempted after a missing Groq key or an eligible provider failure. Malformed AI output, invalid requests, and validation failures do not switch providers.

Both providers receive redacted source code, and their output is validated by the same review or Auto-Fix pipeline.

### Repository dashboard

The Dashboard can link the configured CodeGuard GitHub repository by its `owner/repository` name.

Repository linking uses a short-lived GitHub App installation token scoped to `metadata:read` and the configured repository ID.

The trusted `codeguard-pr-review.yml` workflow persists only findings that it publishes as inline comments on changed lines.

Configure the backend `CODEGUARD_REVIEW_INGEST_SECRET` and GitHub Actions secrets:

- `CODEGUARD_REVIEW_INGEST_SECRET` (same random value).
- `CODEGUARD_REVIEW_INGEST_URL` (the backend's `/api/internal/github/review-findings` endpoint).

Ingestion authenticates the raw request body with HMAC-SHA256. Do not expose this secret to candidate test jobs.

Dashboard metrics use persisted finding documents, UTC timestamps over the preceding 30 days, per-review deduplication, and the top five hotspot files for each repository. Existing all-time account dashboard metrics are unchanged.

### Test-verified GitHub fix suggestions

The separate `codeguard-r3-verify.yml` workflow is dispatched only after an authenticated user selects a persisted finding from the current PR head.

It checks out the PR head by its pull-request ref, verifies the exact commit, applies the single-hunk patch, then runs the target repository's Python `pytest` suite.

The verification runner has read-only repository permission and no secrets. The separate `codeguard-r3-report.yml` workflow signs the completed run result after tests finish.

The trusted runner exits successfully only when its JUnit report confirms at least one test ran and no test failed or was skipped.

The reporter derives pass/fail from the completed GitHub Actions conclusion, requires a valid identity artifact, and treats artifact status, counts, and logs only as bounded diagnostics.

Only a signed successful result for the same candidate, patch hash, workflow attempt, base SHA, and head SHA may publish a GitHub suggested change.

For each linked repository, install the CodeGuard GitHub App with:

- `metadata:read`
- `contents:read`
- `pull_requests:read/write`
- `actions:read/write`

Deploy the backend with `CODEGUARD_VERIFICATION_SECRET`.

In the target repository's Actions secrets, set:

- `CODEGUARD_VERIFICATION_URL` to the HTTPS backend URL ending in `/api/github/verification/candidates`.
- `CODEGUARD_VERIFICATION_SECRET` to the same random value.

The URL and secret are used only by the trusted `workflow_run` reporter. Do not put them in the verification workflow or pass them to repository tests.

The default branch must contain both R3 workflow files and the trusted `backend/scripts` reporter and runner before dispatch is enabled.

The selectable finding API is:

`GET /api/github/verification/findings?repository_id=...&pull_number=...&head_sha=...`

It requires a Firebase bearer token.

Submit a selected returned finding to:

`POST /api/github/verification/candidates`

with `repository_id`, `pull_number`, `file_path`, and `finding`. The response returns the pending candidate ID.

Repositories without an identifiable Python test suite fail closed and do not publish a suggestion.

Candidate CI retries are bound to their actual GitHub workflow attempt. After a terminal failure, create a fresh candidate rather than rerunning the discarded candidate.

### Project upload deployment limitations

Expired sessions are cleaned hourly and when a new upload is started.

Provide enough free disk for the project plus the file currently being assembled (up to roughly twice the configured project limit for a single-file project).

The deployment must keep the upload volume available to the backend instance for the session lifetime. Local temporary storage may be ephemeral.

This implementation uses process-local locking, so run one backend worker per upload volume. Multi-worker/multi-instance scaling needs shared storage plus cross-process coordination or an object-storage upload provider.

This repository has no production reverse-proxy/API-gateway configuration.

Configure any hosting request-body limit to allow at least the configured `PROJECT_UPLOAD_CHUNK_BYTES` plus headers (16 MiB by default), and verify per-request timeouts.

The 500 MiB legacy ZIP endpoint still processes extracted entries/results in memory. Use the resumable project-folder/ZIP flow for large projects and verify available memory before enabling large legacy ZIP requests.

Browser folder uploads require HTTPS or localhost for Web Crypto checksums.

Firebase Authentication must be configured in both frontend and backend for the new folder-upload API.

No object-storage provider is configured here.

All project fixes are generated as proposals and are applied only after the user explicitly selects **Apply fix** or **Approve and apply unverified fix**.

Every applied project fix creates a backup and updates only the temporary uploaded project copy—not the user's local folder.

Revert the latest change or reanalyze the updated project to refresh findings and score.

The comparison uses line-level additions, removals, and replacements with language syntax highlighting.

---

## 🏗 Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18 + Vite + Bootstrap |
| Backend | Python 3.11 + FastAPI |
| Database | Firebase Firestore |
| Authentication | Firebase Authentication |
| AI Providers | Groq primary + Google Gemini fallback |
| Static Analysis | Python AST + Pylint + Bandit + Tree-sitter |
| Memory | Hindsight |

## 🏗 System Architecture

```text
React + Firebase Authentication
            |
            | Firebase bearer token
            v
      FastAPI application
            |
            +-- Static analyzers
            |     AST, Pylint, Bandit, Tree-sitter
            |     Team standards
            |
            +-- Groq primary
            |       |
            |       +-- Gemini fallback on eligible failures
            |
            +-- Shared response, syntax, grounding,
            |   and source-region validation
            |
            +-- Firestore persistence
            |
            +-- User-scoped project and review history
```

AI providers receive source as prompt text; submitted code is not executed.

Review and Auto-Fix responses are validated before use. Static findings remain separate from AI findings, and Auto-Fix proposals must pass the applicable syntax and source-region checks before they are accepted.

## 📂 Project Structure

```text
code-review-agent/
│
├── frontend/
│   ├── src/
│   │   ├── assets/
│   │   ├── components/
│   │   ├── context/
│   │   ├── pages/
│   │   ├── services/
│   │   ├── styles/
│   │   └── utils/
│   ├── package.json
│   └── .env.example
│
├── backend/
│   ├── app/
│   │   ├── analyzers/
│   │   ├── github_integration/
│   │   ├── routers/
│   │   ├── services/
│   │   └── main.py
│   ├── benchmarks/
│   ├── firebase/
│   ├── reports/
│   ├── scripts/
│   ├── tests/
│   ├── requirements.txt
│   └── .env.example
│
├── screenshots/
├── README.md
└── .gitignore
```

This is a directory-level overview. Local virtual environments, caches, and generated temporary files are intentionally excluded.

---

## 🚀 Getting Started

### Prerequisites

- Python 3.11 or later.
- Node.js 20 or later.
- npm.
- Firebase project with Firestore and Authentication enabled.
- Firebase CLI for deploying Firebase rules.
- Groq API key (primary provider).
- Gemini API key (secondary provider, optional but recommended for fallback).
- Git.

### 1. Clone the repository

```powershell
git clone https://github.com/supriyaankam/codereviewagent.git
cd codereviewagent
```

### 2. Backend Setup

From the repository root:

```powershell
cd backend

# Create virtual environment
python -m venv .venv

# Activate in Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Install backend dependencies
python -m pip install -r requirements.txt

# Create local environment file
Copy-Item .env.example .env
```

If PowerShell blocks virtual environment activation, run:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

For macOS/Linux:

```bash
cd backend

python3 -m venv .venv
source .venv/bin/activate

python -m pip install -r requirements.txt
cp .env.example .env
```

### 3. Configure backend environment

Edit `backend/.env`.

Important settings:

```env
APP_ENV=development

FIREBASE_SERVICE_ACCOUNT_PATH=./firebase/serviceAccountKey.json
FIREBASE_STORAGE_BUCKET=

REVIEW_CURSOR_SECRET=

GROQ_API_KEY=
GEMINI_API_KEY=

GEMINI_REVIEW_MODEL=gemini-3.5-flash-lite
GEMINI_TIMEOUT_MS=30000
GEMINI_AUTOFIX_MODEL=gemini-3.5-flash-lite

AUTOFIX_MAX_CONTEXT_CHARS=14000

HINDSIGHT_MAX_EXPERIENCES=8
HINDSIGHT_ENABLED=true
```

Other optional GitHub App, verification, upload, and HMAC settings are documented in `backend/.env.example`.

Configure both provider keys to enable fallback. If only one is available, the application continues with that provider and preserves static-analysis findings or the original source when AI generation cannot be validated.

### 4. Configure Firebase Admin SDK

Download the Firebase service account JSON from:

Firebase Console → Project Settings → Service Accounts → Generate New Private Key.

Place the downloaded file at:

```text
backend/firebase/serviceAccountKey.json
```

Keep this file private. Never commit it to Git or expose it to the frontend.

### 5. Configure Firebase Cloud Storage

Create a Cloud Storage bucket in Firebase Console.

Set `FIREBASE_STORAGE_BUCKET` to the exact bucket name shown under Storage.

The backend writes project files to Cloud Storage using its Admin SDK credentials.

Project metadata, analysis run counts, structured finding metadata, and scores are stored in Firestore.

AI-generated explanations and code examples are not retained in Project History. Source archives are not stored in Firestore.

If the bucket setting is missing, project upload remains local to backend temporary storage and is not durable across server cleanup or replacement.

Authenticated users can open **Project History** from the app navigation to browse uploaded projects, reopen saved analysis runs, and review findings and quality scores.

The history view intentionally shows structured finding metadata rather than the original AI-generated prose or code examples.

### Project History Legacy Data Cleanup

The backend includes a one-time, allowlist-based migration script for sanitizing legacy Project History documents:

`backend/scripts/cleanup_project_history.py`

The script replaces eligible legacy documents with a sanitized schema containing only approved metadata fields. It does not delete the documents.

**Run a dry run first (recommended).**

From the `backend/` directory, with the virtual environment activated:

```powershell
python -m scripts.cleanup_project_history
```

The default mode is **DRY RUN**. It reports:

- Documents scanned and requiring changes.
- Fields removed, modified, or added.
- Eligible upload records.
- Ordinary projects and ambiguous records skipped.
- Write conflicts.

The report uses field names and counts rather than printing stored finding titles, source code, or document contents.

**Records included and skipped:**

- Only top-level project documents with a valid, non-negative integer `file_count` are eligible.
- Ordinary user-created projects are skipped.
- Projects with missing or invalid upload markers and partial upload metadata are classified as ambiguous and skipped.
- Eligible project documents and their associated files, analysis history, findings, and score history are sanitized using collection-specific allowlists.

**Applying the cleanup**

Only after reviewing the dry-run report and preparing the deployment:

```powershell
python -m scripts.cleanup_project_history --apply
```

The `--apply` option explicitly enables Firestore writes.

**Operational precautions:**

1. Back up the relevant Firestore data before applying the migration.
2. Put the application into maintenance/read-only mode.
3. Stop or drain every backend instance handling Project History uploads, completion, analysis, or scoring.
4. Keep writes paused throughout the apply operation and the subsequent verification dry run.
5. Review the resulting counts and conflicts before restoring normal writes.

Each changed document is re-read inside a Firestore transaction and compared with its previously observed update time. Documents that changed concurrently, or whose transaction is aborted, are skipped and counted as conflicts.

**Important:** The migration is not atomic across all documents. If a later write fails, earlier successful writes are not automatically rolled back. Review the report and investigate failures before resuming normal application writes.

### 6. Configure Firebase rules

Before deploying Firebase rules, verify that your Firebase CLI configuration points to the correct Firebase project and includes the Firestore and Storage rules files.

After selecting your Firebase project:

```powershell
firebase use YOUR_FIREBASE_PROJECT_ID
```

Deploy only the Firebase resources configured in your `firebase.json`. For example, if both Firestore and Storage rules are configured:

```powershell
firebase deploy --only firestore:rules,storage
```

Do not deploy until the project ID and rule file paths have been checked.

### 7. Start the backend

Run from the `backend/` directory with the virtual environment activated:

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

Backend:

`http://127.0.0.1:8001`

API documentation:

`http://127.0.0.1:8001/docs`

### 8. Frontend Setup

Open a second terminal from the repository root:

```powershell
cd frontend

# Install dependencies
npm.cmd install

# Create local environment file
Copy-Item .env.example .env
```

For macOS/Linux:

```bash
cd frontend
npm install
cp .env.example .env
```

### 9. Configure frontend Firebase environment

Edit `frontend/.env`:

```env
VITE_FIREBASE_API_KEY=
VITE_FIREBASE_AUTH_DOMAIN=
VITE_FIREBASE_PROJECT_ID=
VITE_FIREBASE_STORAGE_BUCKET=
VITE_FIREBASE_MESSAGING_SENDER_ID=
VITE_FIREBASE_APP_ID=
```

Find these values in:

Firebase Console → Project Settings → Your Apps → SDK Setup and Configuration.

Do not put Firebase Admin service account credentials or backend AI provider secrets in frontend environment variables.

### 10. Start the frontend

Windows PowerShell:

```powershell
npm.cmd run dev
```

macOS/Linux:

```bash
npm run dev
```

Frontend:

`http://localhost:3000`

During local development, Vite proxies `/api/*` requests to the backend at `http://127.0.0.1:8001`.

---

## 🧪 Testing and Quality Checks

### Backend tests

Run from the `backend/` directory with the backend virtual environment activated:

```powershell
python -m unittest discover -s tests -v
```

The recorded verification run completed:

- 615 tests run.
- 2 skipped.
- Remaining tests passed.
- 0 failures.

### Backend coverage

Install the optional coverage tool:

```powershell
python -m pip install coverage
```

Run coverage with branch measurement enabled:

```powershell
python -m coverage run --branch --source=app -m unittest discover -s tests
```

Generate the report:

```powershell
python -m coverage report -m
```

Recorded result:

**78% total coverage with branch measurement enabled.**

This exceeds the NFR target of at least 60%.

### Optional pytest execution

If pytest is installed:

```powershell
python -m pip install pytest
python -m pytest -q
```

### Frontend tests

Run from the `frontend/` directory:

```powershell
npm.cmd test
```

Recorded result:

- 83 tests passed.
- 0 failures.

### Frontend lint

```powershell
npm.cmd run lint
```

Recorded result: completed without errors.

### Frontend production build

```powershell
npm.cmd run build
```

Recorded result: production build completed successfully.

Vite may report a large JavaScript chunk warning. This does not mean the production build failed.

---

## 🔄 Example Review-to-Fix Workflow

1. Sign in with a Firebase Auth account and open **Code Review**.
2. Select the language, enter source code, and submit a review.
3. Static findings are produced independently; Groq performs AI review when configured, with Gemini as an eligible-failure fallback.
4. Inspect line-anchored findings and request an individual fix proposal.
5. Review the proposed source diff.
6. Apply the proposal only after checking it. Static re-analysis determines whether a selected finding can be reported as independently verified.
7. Save or revisit the review through **Review History**.
8. Uploaded project fixes remain proposals until explicitly applied and can be reverted within the temporary project workspace.

---

## ⚠️ Known Limitations

- AI providers, Firebase Authentication, Firestore, and Cloud Storage require valid deployment credentials. Automated tests use mocks and do not prove live provider or Firebase availability.
- Static-analysis coverage varies by language. Non-Python languages do not have the same general-purpose lint and vulnerability coverage as Python.
- Quality scores and AI reviews are aids for prioritization, not proof that software is secure or defect-free.
- Large project uploads depend on deployment disk, request-size, timeout, and storage settings. The documented upload ceilings are configurable limits, not guarantees of hosting capacity.
- Local temporary storage may be ephemeral.
- The project upload implementation uses process-local locking; multi-worker/multi-instance deployment requires shared storage and cross-process coordination or an object-storage upload provider.
- The repository does not include production reverse-proxy/API-gateway configuration.
- AI provider quota limits can prevent AI review or Auto-Fix generation. Static analysis remains independent.

---

## 🔌 API Endpoints

The following table summarizes the main API route groups and representative operations. Nested upload and verification routes are documented in the interactive FastAPI API documentation.

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/analyze` | Static code analysis |
| POST | `/api/review` | AI-assisted and static code review |
| GET, POST | `/api/projects` | List and create projects |
| GET | `/api/projects/history` | Retrieve project history |
| GET | `/api/projects/history/{project_id}/analyses` | Retrieve project analysis history |
| GET | `/api/projects/history/{project_id}/analyses/{analysis_id}` | Retrieve a saved analysis |
| GET, POST | `/api/reviews` | List and save reviews |
| GET | `/api/reviews/page` | Paginated review history |
| GET | `/api/reviews/trash/page` | Paginated deleted review history |
| POST | `/api/reviews/trash/{review_id}/restore` | Restore a deleted review |
| DELETE | `/api/reviews/trash/{review_id}` | Permanently delete a trashed review |
| DELETE | `/api/reviews/{review_id}` | Delete a review |
| GET | `/api/reviews/latest` | Retrieve latest review |
| GET | `/api/reviews/{review_id}` | Retrieve a specific review |
| POST | `/api/reviews/fix` | Generate an Auto-Fix proposal |
| PATCH | `/api/reviews/{review_id}/autofix` | Update saved Auto-Fix state |
| GET, POST | `/api/feedback` | Retrieve and submit feedback |
| GET, POST, PUT, DELETE | `/api/standards` | Manage team standards |
| GET | `/api/dashboard` | Dashboard statistics |
| GET, POST | `/api/dashboard/repositories` | Manage repositories |
| GET | `/api/dashboard/repository-stats` | Repository statistics |
| POST | `/api/fix/code` | Legacy code Auto-Fix |
| POST | `/api/fix/code/validate` | Validate proposed code |
| POST | `/api/fix/upload` | Upload file or ZIP for Auto-Fix |
| POST | `/api/fix/project-uploads` | Create a project upload |
| POST | `/api/fix/project-uploads/archive` | Upload a project archive |
| GET, POST | `/api/github/verification/findings` | Retrieve verification findings |
| POST | `/api/github/verification/candidates` | Create a verification candidate |
| POST | `/api/internal/github/review-findings` | Internal GitHub review ingestion |

The Auto-Fix project-upload router also includes chunk upload, completion, file listing, analysis, quality scoring, fix proposal, apply, reject, and restore operations.

The GitHub verification router also includes candidate-result reporting.

See the interactive API documentation for the complete route list, request schemas, and response models:

`http://127.0.0.1:8001/docs`

---

## 🔐 Security

- API keys and service account credentials must never be committed to Git.
- Submitted code is never executed; it is parsed and analyzed as text.
- Firebase Admin SDK runs server-side only; credentials are never sent to the frontend.
- Code-analysis and user-data endpoints require Firebase-verified bearer tokens.
- Persisted reviews, projects, feedback, and standards are scoped to the authenticated user.
- Firestore and Storage rules restrict client access to owner-scoped data.
- GitHub verification uses a separate trusted reporting workflow.
- Candidate test jobs do not receive the privileged verification secret.
- AI-generated fixes remain proposals until explicitly accepted.
- Source-region, syntax, and applicable static validation checks are performed before fixes are treated as verified.

---

## 📄 License

No license file is currently included. Choose and add a license before redistributing this project.

---

## 📊 R2 – Benchmark Evaluation

CodeGuard AI evaluates its static analyzer and AI-assisted code review using a benchmark dataset of 60 Python samples (30 buggy and 30 clean).

### Evaluation Results

| Metric | Static Only | AI + Static |
|---|---:|---:|
| True Positives | 21 | 23 |
| False Positives | 2 | 8 |
| True Negatives | 28 | 22 |
| False Negatives | 9 | 7 |
| Detection Rate | 70.0% | 76.7% |
| False Positive Rate | 6.7% | 26.7% |

### AI Reliability

- AI available: 40/60 samples (66.7%).
- AI unavailable: 20/60 samples (33.3%).
- AI line-reference audit: 9/9 valid (100%).

### Evaluation Observations

- Static analysis met both configured targets: detection rate of at least 70% and false-positive rate of at most 25%.
- AI + Static improved detection from 70.0% to 76.7%.
- AI + Static false-positive rate increased to 26.7%, exceeding the configured 25% target.
- Combined evaluation is inconclusive because AI was unavailable for 20 samples.
- AI-unavailable results are not counted as AI detections; static findings are retained.
- Line-reference validation checks that cited lines exist and are nonblank; it does not prove semantic correctness.
- Benchmark source code is analyzed as text and is never executed.

### Detailed Benchmark Reports

- [R2 Benchmark Report](backend/reports/r2-benchmark.md)
- [Benchmark Dataset Manifest](backend/benchmarks/manifest.json)

---

## 📈 NFR Verification

Verification performed on **20 December 2026**.

| Requirement | Verified Result | Status |
|---|---|---|
| Backend automated tests | 615 tests run, 2 skipped, 0 failures | Pass |
| Backend total coverage | 78%, with branch measurement enabled | Pass |
| Frontend automated tests | 83 passed, 0 failures | Pass |
| Frontend lint | Completed without errors | Pass |
| Frontend production build | Successful | Pass |
| API integration testing | GitHub verification API tests with mocked external services | Pass |
| 300-line static analysis service benchmark | Maximum observed: 0.636 seconds | Pass |
| 300-line AI-assisted review performance | Provider quota prevented successful AI verification | Pending |

### Performance Verification

The NFR performance benchmark uses a generated Python source file containing 300 lines and measures static analysis and AI review separately.

Three recorded runs showed:

- Static analysis average: 0.453 seconds.
- Static analysis maximum: 0.636 seconds.
- AI review requests did not successfully complete because the configured providers returned quota-exhaustion errors.
- Complete AI-assisted review performance is therefore not yet verified against the 60-second target.
- Unsuccessful or unavailable AI requests are not counted as successful AI-assisted performance measurements.

**Scope:** The recorded static timing measures the analysis service, not the complete GitHub PR workflow, Firebase persistence, or end-to-end request time.

The recorded performance reports are stored separately under:

`backend/reports/nfr-performance-300-lines-*.json`

### Integration Test Scope

GitHub verification API integration tests exercise real FastAPI routes and application orchestration using mocked external GitHub services and in-memory persistence.

These are API integration tests, not full browser-to-backend end-to-end tests.

Automated tests do not establish live Firebase or AI provider availability.

---

## Project Information

- **Project:** CodeGuard AI
- **Repository:** https://github.com/supriyaankam/codereviewagent.git
- **Backend:** FastAPI
- **Frontend:** React + Vite
- **AI providers:** Groq + Google Gemini