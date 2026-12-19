# ðŸ¤– CodeGuard AI

> An AI-powered Code Review Agent that learns from a team's previous code reviews and uses that knowledge to provide **personalized, consistent, and context-aware** code review feedback.

[![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-green?logo=fastapi)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18-blue?logo=react)](https://reactjs.org)
[![Firebase](https://img.shields.io/badge/Firebase-Firestore%20%2B%20Auth-orange?logo=firebase)](https://firebase.google.com)
[![Groq](https://img.shields.io/badge/AI-Groq%20%2B%20Gemini-purple)](https://groq.com)

---

## ðŸ“¸ Screenshots

### ðŸ” Login
![Login Page](screenshots/loginpage.jpeg)

### ðŸ“Š Dashboard
Real-time statistics from Firestore â€” total reviews, issues found, critical issues, accepted/rejected suggestions, and recent review history.

![Dashboard](screenshots/dashboard.jpeg)

### ðŸ” Code Review
Paste code, select language and project name, then click **Review Code** to get AI-powered analysis.

![Code Review](screenshots/review.jpeg)

### ðŸ“‹ Review Results
Structured results with severity badges (Critical, Warning, Info), source tool labels (AST/Pylint/Bandit/AI), line numbers, explanations, and suggested fixes.

![Review Results](screenshots/review_results.jpeg)

### ðŸ”§ AI Auto-Fix
AI-generated code proposals are shown for review and independently re-analyzed. A changed single-file proposal can be downloaded only after validation passes and the user explicitly accepts it.

![AI Auto-Fix](screenshots/autofix.jpeg)

### ðŸ“ Upload Project (Auto-Fix)
Upload a single file for the existing Auto-Fix flow, or upload a folder/ZIP as a project. Project uploads preserve relative paths and support analysis, scoring, per-finding fix proposals, explicit application, and reverting the latest accepted change.


### ðŸ“œ Review History
Complete history of all past reviews with project name, language, risk level, issue count, status, date, and AI summary.

![Review History](screenshots/review_history.jpeg)

---

## âœ¨ Features

- **ðŸ” AI Code Review** â€” Groq is primary, with Gemini fallback for eligible provider failures; reviews include team standards and past-review context, and AI-only findings include confidence labels
- **ðŸ›  Static Analysis** â€” Python AST, Pylint, and Bandit, plus parser-backed syntax and literal-credential checks for the other bundled languages
- **ðŸ“ˆ Quality Score** â€” A deterministic 0â€“100 score with category breakdown, findings, and measurable Python complexity
- **ðŸ§‘â€ðŸŽ“ Beginner Explanations** â€” Toggle between concise technical findings and plain-language explanations
- **ðŸ”§ AI Fix Proposals** â€” Generate a proposal for an individual finding, compare it with the current source, and explicitly apply it to the editor; Groq is primary with Gemini fallback
- **ðŸ”§ AI Auto-Fix** â€” Existing upload/manual correction workflow remains available; fixed code downloads require successful validation and explicit user acceptance
- **ðŸ“ Project Upload** â€” Upload single files and ZIP archives, or nested project folders up to the configured chunked-upload limit
- **ðŸ· Team Standards** â€” Define team-specific coding rules that the AI checks against
- **ðŸ§  Memory Layer** â€” Hindsight stores accepted/rejected feedback so future reviews reflect team preferences
- **ðŸ‘ Human Feedback** â€” Accept, Reject, or Modify each AI suggestion with reasons
- **ðŸ“Š Live Dashboard** â€” Real Firestore-backed statistics updated after every review
- **ðŸ“œ Review History** â€” Persistent history of all reviews across sessions
- **ðŸ” Authentication** â€” Firebase Email/Password and Google sign-in

### Review behavior and score

Python submissions use Python AST, Pylint, Bandit, and syntax-tree-based literal credential checks. JavaScript/JSX, TypeScript/TSX, Java, C#, Go, Ruby, PHP, C, C++, Rust, Kotlin, and Swift receive Tree-sitter syntax validation, literal credential checks, and enabled team-standard checks. JavaScript also receives conservative checks for likely undefined names, assignment in `if`/`while` conditions, inclusive array-length loop bounds, selected accumulator overwrites, and direct property access on `null`; these checks are not a general type or control-flow analysis. C, C#, Go, Java, Kotlin, Rust, and Swift also receive straight-line local unused-assignment checks; functions involving control flow, closures, or side-effecting expressions are conservatively skipped for this rule. For C, C#, Go, Java, Kotlin, and Rust, simple `if`/`else` paths merge initialization state conservatively. Matching known numeric values are merged only for C, Go, and Java, where built-in arithmetic cannot be overloaded; nested and unsupported control flow is not assumed to be safe. Other non-Python languages do not provide general undefined-name, semantic, lint, or vulnerability analysis; Groq AI review supplements them. Manual Code Review submissions are checked using Tree-sitter parsers and conservative language signals before analysis. Clear selected-versus-detected mismatches are rejected; ambiguous JavaScript/TypeScript and C/C++ snippets require confirmation. Syntax errors alone are not treated as evidence of a language mismatch. The `Other` option remains available for AI-only review, without a quality score when no supported static analyzer is available. AI-reported line locations and explicitly named symbols are checked against the submitted source, and AI-only findings retain confidence labels. The AI receives at most the first 12,000 characters for review; static checks inspect the full submitted source (up to 100,000 characters). Individual finding fixes send a bounded, location-targeted source region plus relevant context (14,000 characters by default), rather than the whole large file. Python regions prefer complete function, class, or statement boundaries; other parser-supported languages prefer a complete syntax-tree statement or declaration. Proposed fixes are re-analyzed, and a fix is not marked verified when the available analyzer cannot check its finding type. Whole-file/manual conversion requests remain limited to the original 14,000-character service limit. Submitted code is never executed.

The score starts at 100 and subtracts 20 for each unique critical finding, 12 for error, 5 for warning, and 1 for info. Static and AI duplicates are counted once within each file; lower-confidence AI-only suggestions are excluded. Python function cyclomatic complexity above 10 adds 2 points per step, capped at 30 per file, without double-counting complexity findings. The project score aggregates these per-file penalties and clamps the result to 0â€“100. A manual Code Review score is unavailable when language validation rejects a submission, static analysis fails, or no supported static analyzer is available. The project score includes only analyzed files; its coverage and failed/skipped file counts are shown. It is a review aid, not a guarantee that code is bug-free. Complexity is reported as unavailable for other languages and invalid Python.

### Large project folder uploads

The Auto-Fix page can select a folder (in browsers that support directory selection) and upload its files sequentially in 16 MiB chunks, or upload a ZIP archive (500 MiB compressed / 500 MiB extracted source limit, 20 MiB per source file). The backend writes uploads to temporary disk storage, preserves relative paths, verifies folder chunks with SHA-256, and binds project sessions to the authenticated Firebase user. Interrupted folder uploads can resume by selecting the same folder again in the same browser profile. Folder uploads default to a 4 GiB aggregate limit; this is a configured ceiling, not a guarantee that a hosting environment has enough capacity.

After upload, the file list marks unsupported extensions, hidden/dependency/generated paths, binary content, and source files over 20 MiB as skipped by default. Users may select up to 200 supported files; analysis is sent in sequential requests of at most 20 files and 64 MiB of source content. Larger selections are split into bounded requests. Static analysis checks each selected file; AI review is issued one file at a time and uses at most the first 12,000 characters, with no full-project prompt. Unselected files are not sent to the AI provider. Each finding has a **Fix this issue** action: it generates a proposal for a bounded source region, which the user must review and explicitly apply. Python fixes prefer the complete containing function/class and fall back to a smaller AST statement only when needed; the proposal is mapped back using an exact source snapshot and applied only after the source hash and patch region are verified. Unsupported or failed static validation requires explicit approval. Applied fixes update only the temporary uploaded project copy, create a backup, and can be restored. The default source-plus-context budget per finding-level fix is 14,000 characters and can be lowered with `AUTOFIX_MAX_CONTEXT_CHARS`; large files are not sent whole to the fix model. The legacy single-file/ZIP Auto-Fix endpoint accepts 50 MiB single files and 500 MiB ZIP archives (500 MiB total extracted source; 20 MiB per source entry); it returns reviewable proposals only and does not provide direct ZIP downloads.

On the Code Review page, the individual **Suggest a fix for this finding** action also uses location-targeted source extraction for large files. The separate whole-file **Fix Code** / conversion action and legacy single-file Auto-Fix request retain the 14,000-character limit.

Finding-level AutoFix sends one Groq request for the selected finding; it does not issue a separate fix request for every finding. On eligible Groq provider failures, it makes one Gemini backup request when `GEMINI_API_KEY` is configured. Invalid requests and local programming errors do not trigger failover. If both providers fail, the original source is preserved. The Groq SDK's implicit retries are disabled for AutoFix requests.

Configure these values in `backend/.env` (also listed in [`backend/.env.example`](backend/.env.example)):

| Setting | Default | Purpose |
|---|---:|---|
| `GROQ_API_KEY` | unset | Primary AI provider key; configure one or both provider keys |
| `GEMINI_API_KEY` | unset | Secondary AI provider key; used when Groq is unavailable or has an eligible provider failure |
| `GEMINI_REVIEW_MODEL` | `gemini-3.5-flash-lite` | Gemini model used for AI Code Review |
| `GEMINI_AUTOFIX_MODEL` | `gemini-3.5-flash-lite` | Gemini model used for Auto-Fix fallback |
| `MAX_PROJECT_UPLOAD_BYTES` | `4294967296` | Aggregate folder upload limit in bytes |
| `PROJECT_UPLOAD_CHUNK_BYTES` | `16777216` | Chunk size; must be between 64 KiB and 16 MiB |
| `PROJECT_UPLOAD_TTL_HOURS` | `24` | Expiration for uploaded projects and incomplete sessions |
| `PROJECT_UPLOAD_TEMP_DIR` | OS temporary directory | Optional upload storage path or mounted volume |
| `PROJECT_UPLOAD_SKIP_DIRS` | empty | Additional comma-separated directory names to skip |
| `PROJECT_MAX_ANALYSIS_FILES` | `200` | Maximum selected files per analysis pass (200 hard ceiling) |
| `PROJECT_MAX_ANALYSIS_REQUEST_FILES` | `20` | Maximum files per API request (20 hard ceiling) |
| `PROJECT_MAX_ANALYSIS_BATCH_BYTES` | `67108864` | Maximum source bytes per request (128 MiB hard ceiling) |
| `PROJECT_MAX_ANALYSIS_FILE_BYTES` | `20971520` | Maximum source file size to analyze (20 MiB hard ceiling) |
| `AUTOFIX_MAX_CONTEXT_CHARS` | `14000` | Maximum targeted source region plus context sent for a finding-level AI fix (1000â€“14000) |
| `CODEGUARD_GITHUB_APP_ID` | unset | CodeGuard GitHub App ID used for short-lived installation tokens |
| `CODEGUARD_GITHUB_APP_INSTALLATION_ID` | unset | Installation ID for the CodeGuard-only repository |
| `CODEGUARD_GITHUB_APP_PRIVATE_KEY` | unset | GitHub App private key; store in a secret manager |
| `CODEGUARD_GITHUB_APP_REPOSITORY_ID` | unset | Numeric ID restricting App tokens and dashboard linking to CodeGuard |
| `CODEGUARD_REVIEW_INGEST_SECRET` | unset | HMAC secret authenticating trusted PR-review finding ingestion |
| `CODEGUARD_VERIFICATION_SECRET` | unset | HMAC secret for the isolated CI result reporter; never expose it to PR tests |

Groq remains the primary provider. Gemini is only attempted after a missing Groq
key or an eligible provider failure; malformed AI output, invalid requests, and
validation failures do not switch providers. Both providers receive redacted
source code and their output is validated by the same review or Auto-Fix
pipeline.

### Repository dashboard

The Dashboard can link the configured CodeGuard GitHub repository by its
`owner/repository` name. Repository linking uses a short-lived GitHub App
installation token scoped to `metadata:read` and the configured repository ID.
The trusted `codeguard-pr-review.yml` workflow persists only findings
that it publishes as inline comments on changed lines. Configure the backend
`CODEGUARD_REVIEW_INGEST_SECRET` and GitHub Actions secrets
`CODEGUARD_REVIEW_INGEST_SECRET` (same random value) and
`CODEGUARD_REVIEW_INGEST_URL` (the backend's
`/api/internal/github/review-findings` endpoint). Ingestion authenticates the
raw request body with HMAC-SHA256; do not expose this secret to candidate test
jobs. Dashboard metrics use persisted finding documents, UTC timestamps over
the preceding 30 days, per-review deduplication, and the top five hotspot files
for each repository (plus the existing aggregate top-five field for compatibility).
Existing all-time account dashboard metrics are unchanged.

### Test-verified GitHub fix suggestions

The separate `codeguard-r3-verify.yml` workflow is dispatched only after an
authenticated user selects a persisted finding from the current PR head. It
checks out the PR head by its pull-request ref, verifies the exact commit, applies
the single-hunk patch, then runs the target repository's Python `pytest` suite.
The verification runner has read-only repository permission and no secrets;
the separate `codeguard-r3-report.yml` workflow signs the completed run result
after tests finish. The trusted runner exits successfully only when its JUnit
report confirms at least one test ran and no test failed or was skipped. The
reporter derives pass/fail from the completed GitHub Actions conclusion, requires
a valid identity artifact, and treats artifact status, counts, and logs only as
bounded diagnostics. Only a signed successful result for the same candidate,
patch hash, workflow attempt, base SHA, and head SHA may publish a GitHub
suggested change.

For each linked repository, install the CodeGuard GitHub App with
`metadata:read`, `contents:read`, `pull_requests:read/write`, and `actions:read/write`.
Deploy the backend with `CODEGUARD_VERIFICATION_SECRET`. In the target
repository's Actions secrets, set `CODEGUARD_VERIFICATION_URL` to the HTTPS
backend URL ending in `/api/github/verification/candidates` and set
`CODEGUARD_VERIFICATION_SECRET` to the same random value. The URL and secret
are used only by the trusted `workflow_run` reporter; do not put them in the
verification workflow or pass them to repository tests. The default branch
must contain both R3 workflow files and the trusted `backend/scripts` reporter
and runner before dispatch is enabled.

The selectable finding API is
`GET /api/github/verification/findings?repository_id=...&pull_number=...&head_sha=...`
with a Firebase bearer token. Submit a selected returned finding to
`POST /api/github/verification/candidates` with `repository_id`, `pull_number`,
`file_path`, and `finding`; the response returns the pending candidate ID.
Repositories without an identifiable Python test suite fail closed and do not
publish a suggestion. Candidate CI retries are bound to their actual GitHub
workflow attempt; after a terminal failure, create a fresh candidate rather
than rerunning the discarded candidate.

Expired sessions are cleaned hourly and when a new upload is started. Provide enough free disk for the project plus the file currently being assembled (up to roughly twice the configured project limit for a single-file project). The deployment must keep the upload volume available to the backend instance for the session lifetime; local temporary storage may be ephemeral. This implementation uses process-local locking, so run one backend worker per upload volume; multi-worker/multi-instance scaling needs shared storage plus cross-process coordination or an object-storage upload provider. This repository has no production reverse-proxy/API-gateway configuration. Configure any hosting request-body limit to allow at least the configured `PROJECT_UPLOAD_CHUNK_BYTES` plus headers (16 MiB by default), and verify per-request timeouts. The 500 MiB legacy ZIP endpoint still processes extracted entries/results in memory; use the resumable project-folder/ZIP flow for large projects and verify available memory before enabling large legacy ZIP requests. Browser folder uploads require HTTPS or localhost for Web Crypto checksums. Firebase Authentication must be configured in both frontend and backend for the new folder-upload API. No object-storage provider is configured here.

All project fixes are generated as proposals and are applied only after the user explicitly selects **Apply fix** or **Approve and apply unverified fix**. Every applied project fix creates a backup and updates only the temporary uploaded project copyâ€”not the user's local folder. Revert the latest change or reanalyze the updated project to refresh findings and score. The comparison uses line-level additions, removals, and replacements with language syntax highlighting.

---

## ðŸ— Tech Stack

| Layer          | Technology                   |
|----------------|------------------------------|
| Frontend       | React 18 + Vite + Bootstrap  |
| Backend        | Python 3.11 + FastAPI        |
| Database       | Firebase Firestore           |
| Authentication | Firebase Authentication      |
| AI Providers   | Groq primary + Google Gemini fallback |
| Static Analysis| Python AST + Pylint + Bandit |
| Memory         | Hindsight (Firestore-backed) |

## ðŸ— System Architecture

```text
React + Firebase Authentication
              â”‚ bearer token
              â–¼
       FastAPI application
        â”œâ”€â”€ static analyzers (AST, Pylint, Bandit, Tree-sitter, team standards)
        â”œâ”€â”€ Groq primary â†’ Gemini fallback on eligible provider failures
        â”œâ”€â”€ shared response, syntax, grounding, and source-region validation
        â””â”€â”€ Firestore persistence and user-scoped project/review history
```

AI providers receive source as prompt text; submitted code is not executed.
Review and Auto-Fix responses are validated before use. Static findings remain
separate from AI findings, and Auto-Fix proposals must pass the applicable
syntax and source-region checks before they are accepted.

---

## ðŸ“‚ Project Structure

```
code-review-agent/
â”œâ”€â”€ frontend/                  # React.js application
â”‚   â”œâ”€â”€ src/
â”‚   â”‚   â”œâ”€â”€ pages/             # Dashboard, CodeReview, AutoFix, ReviewHistory, TeamStandards
â”‚   â”‚   â”œâ”€â”€ components/        # Layout, ProtectedRoute
â”‚   â”‚   â”œâ”€â”€ context/           # AuthContext
â”‚   â”‚   â”œâ”€â”€ services/          # firebase.js, authService, firestoreService
â”‚   â”‚   â””â”€â”€ styles/            # CSS modules
â”‚   â””â”€â”€ .env.example
â”œâ”€â”€ backend/                   # Python FastAPI application
â”‚   â”œâ”€â”€ app/
â”‚   â”‚   â”œâ”€â”€ routers/           # review, reviews, feedback, standards, dashboard, fix, analyze
â”‚   â”‚   â”œâ”€â”€ services/          # ai_reviewer, firebase_service, code_analyzer, auto_fix_service
â”‚   â”‚   â”œâ”€â”€ analyzers/         # python_analyzer, security_analyzer, base
â”‚   â”‚   â””â”€â”€ main.py
â”‚   â”œâ”€â”€ firebase/              # Place serviceAccountKey.json here (not committed)
â”‚   â”œâ”€â”€ requirements.txt
â”‚   â””â”€â”€ .env.example
â”œâ”€â”€ screenshots/               # UI screenshots
â”œâ”€â”€ README.md
â””â”€â”€ .gitignore
```

---

## ðŸš€ Getting Started

### Prerequisites

- Python 3.11+
- Node.js 20+
- Firebase project with Firestore + Authentication enabled
- Groq API key (primary; free at [console.groq.com](https://console.groq.com))
- Gemini API key for secondary-provider fallback (configure both providers for failover)

---

### Backend Setup

```bash
cd backend

# Create and activate virtual environment
python -m venv venv

# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Copy environment template
cp .env.example .env
```

Edit `backend/.env`:

```env
FIREBASE_SERVICE_ACCOUNT_PATH=./firebase/serviceAccountKey.json
FIREBASE_STORAGE_BUCKET=<exact bucket name from Firebase Console>
GROQ_API_KEY=your_groq_api_key_here
GEMINI_API_KEY=
GEMINI_REVIEW_MODEL=gemini-3.5-flash-lite
GEMINI_AUTOFIX_MODEL=gemini-3.5-flash-lite
```

Configure both provider keys to enable fallback. If only one is available, the
application continues with that provider and preserves static-analysis
findings or the original source when AI generation cannot be validated.

Place your Firebase service account JSON at:
```
backend/firebase/serviceAccountKey.json
```

Create a Cloud Storage bucket in the Firebase Console and set
`FIREBASE_STORAGE_BUCKET` to the exact bucket name shown under **Storage**. The
backend writes project files to Cloud Storage using its Admin SDK credentials;
project metadata, analysis run counts, structured finding metadata, and scores
are stored in Firestore. AI-generated explanations and code examples are not
retained in Project History. Source archives are not stored in Firestore. If
the bucket setting is missing, project upload remains local to backend
temporary storage and is not durable across server cleanup or replacement.

Authenticated users can open **Project History** from the app navigation to
browse uploaded projects, reopen saved analysis runs, and review their findings
and quality scores. Firestore retains the analysis history, but source code is
not copied into Firestore; durable source-file retention requires a configured
Cloud Storage bucket. The history view intentionally shows structured finding
metadata rather than the original AI-generated prose or code examples.

To inspect legacy Project History documents, run this from the `backend`
directory:

```powershell
python -m scripts.cleanup_project_history
```

This is a dry run. It reports per-collection scan/change counts and field-level
removal, normalization, and addition counts without printing field values,
document IDs, or source content. Review it before explicitly applying the
allowlist cleanup with `python -m scripts.cleanup_project_history --apply`.
The migration only processes top-level project documents with the existing
non-negative integer `file_count` upload marker. Ordinary user-created projects
and all of their subcollections are skipped. Documents missing or containing an
invalid `file_count` are classified as ambiguous when upload-only metadata is
present (such as `storage_backend`, `archive_storage_path`, analysis linkage, or
an upload status); these records and their subcollections are also skipped.
The report separately counts eligible history uploads, ordinary projects, and
ambiguous/partial records. It rewrites only matching upload records and their
history subcollections with safe structured fields; it does not delete records.
Before applying cleanup, put the application in maintenance/read-only mode and
stop or drain every backend instance handling Project History uploads,
completion, analysis, or scoring. Keep writes paused through the apply run and a
post-cleanup dry run. Each changed document is re-read and replaced in a
Firestore transaction. A document changed since the migration scan, or
concurrently before transaction commit, is skipped and counted as a conflict.
Other write errors stop the migration, but earlier per-document writes are not
rolled back.

Deploy the included owner-scoped rules after selecting your Firebase project:

```powershell
firebase use YOUR_FIREBASE_PROJECT_ID
firebase deploy --only firestore:rules,storage
```

The backend uses authenticated, checksummed chunks for folder uploads. The
configured 4 GiB ceiling is only a software limit: actual support depends on
available backend temporary disk, hosting request limits/timeouts, bucket
permissions, and Storage quota/billing. The project ZIP route accepts up to
500 MiB compressed and extracts at most 500 MiB of supported source files, with
a 20 MiB per-entry limit. The backend checks available local disk space before
accepting uploads, but a deployment must still be validated at the intended
size.

Start the backend:

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

Backend runs at: **http://127.0.0.1:8001**
API docs: **http://127.0.0.1:8001/docs**

---

### Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Copy environment template
cp .env.example .env
```

Edit `frontend/.env`:

```env
VITE_FIREBASE_API_KEY=your_api_key
VITE_FIREBASE_AUTH_DOMAIN=your_project.firebaseapp.com
VITE_FIREBASE_PROJECT_ID=your_project_id
VITE_FIREBASE_STORAGE_BUCKET=your_project.appspot.com
VITE_FIREBASE_MESSAGING_SENDER_ID=your_sender_id
VITE_FIREBASE_APP_ID=your_app_id
```

Start the frontend:

```bash
npm run dev
```

Frontend runs at: **http://localhost:3000**

During local development, Vite proxies `/api/*` requests to the backend at
**http://127.0.0.1:8001**.

Run frontend tests and checks:

```bash
npm test
npm run lint
npm run build
```

Run the complete backend test suite from the `backend/` directory using pytest:


```bash
cd backend
python -m pytest -q
```

### Example review-to-fix workflow

1. Sign in with a Firebase Auth account and open **Code Review**.
2. Select the language, enter source code, and submit a review. Static findings
   are produced independently; Groq performs AI review when configured, with
   Gemini as an eligible-failure fallback.
3. Inspect line-anchored findings and request an individual fix proposal.
4. Review the proposed source diff. Apply it only after checking the proposal;
   static re-analysis determines whether a selected finding can be reported as
   independently verified.
5. Save or revisit the review through **Review History**. Uploaded project
   fixes remain proposals until explicitly applied and can be reverted within
   the temporary project workspace.

## âš ï¸ Known limitations

- AI providers, Firebase Authentication, Firestore, and Cloud Storage require
  valid deployment credentials; automated tests use mocks and do not prove
  live provider or Firebase availability.
- Static-analysis coverage varies by language. Non-Python languages do not
  have the same general-purpose lint and vulnerability coverage as Python.
- Quality scores and AI reviews are aids for prioritization, not proof that
  software is secure or defect-free.
- Large project uploads depend on deployment disk, request-size, timeout, and
  storage settings. The documented upload ceilings are configurable limits,
  not guarantees of hosting capacity.

---

## ðŸ”Œ API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/review` | Full AI + static code review |
| `POST` | `/api/analyze` | Stateless static analysis |
| `GET`  | `/api/dashboard` | Real-time dashboard statistics |
| `GET`  | `/api/reviews` | Review history for a user |
| `POST` | `/api/reviews/fix` | AI auto-fix code |
| `POST` | `/api/fix/code` | Legacy single-file/ZIP Auto-Fix |
| `POST` | `/api/fix/upload` | Upload file/ZIP and return reviewable, validated proposals |
| `POST` | `/api/feedback` | Submit Accept/Reject/Modify feedback |
| `GET`  | `/api/standards` | Get team standards |
| `POST` | `/api/standards` | Create team standard |
| `GET`  | `/api/firebase/health` | Firebase connection test |
| `GET`  | `/api/groq-test` | Groq API connection test |

---

## ðŸ”’ Security

- API keys and service account credentials are **never committed** to Git
- Submitted code is **never executed** â€” only parsed and analyzed as text
- Firebase Admin SDK runs **server-side only** â€” credentials never sent to frontend
- Code-analysis and user-data endpoints require Firebase-verified bearer tokens.
  Persisted reviews, projects, feedback, and standards are scoped to that user
- Firestore and Storage rules restrict client access to owner-scoped data

---

## ðŸ“„ License

No license file is currently included. Choose and add a license before
redistributing this project.

---

*Built with â¤ï¸ using React, FastAPI, Firebase, Groq, and Google Gemini*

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
- [R2 Benchmark JSON](backend/reports/r2-benchmark.json)
- [Benchmark Dataset Manifest](backend/benchmarks/manifest.json)
