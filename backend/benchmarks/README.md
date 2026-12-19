# CodeGuard AI R2 benchmark

`manifest.json` contains 30 hand-authored Python bug cases and 30 clean
counterparts. Each buggy sample has a ground-truth category and description,
plus required finding-category and defect-term matching labels. A finding only
detects a bug if its category is allowed by that label and every term group
matches its title or explanation. This intentionally does not treat an
unrelated finding as detection.

The runner calls the existing `analyze_code` and `run_ai_review` functions.
Benchmark snippets are parsed as text and are never executed. The AI reviewer
continues to own semantic source grounding. The benchmark audits returned AI
line references for valid integer line numbers, range, and blank lines; it
does not replace or weaken the reviewer's grounding checks. The audit
denominator is the number of AI findings returned. If there are no returned
findings, the report marks the audit `not_measurable_no_ai_findings` and leaves
the valid-line rate as n/a rather than treating an empty result as a pass.

The runner loads `backend/.env` before importing the reviewer, matching the
backend's startup configuration. Existing process environment variables take
precedence. Provider credentials are never written to benchmark reports.

Metrics are sample-level: each buggy case is a positive, detected only by a
matching finding; each clean case is a negative, flagged if any finding is
returned. Detection rate is `TP / (TP + FN)` and false-positive rate is
`FP / (FP + TN)`. Unmatched findings on buggy cases remain visible per sample
but do not count as a detection. AI-only metrics use only samples where the AI
review succeeded. On AI failure, the combined comparison retains static
findings but records the fallback and does not count them as AI detections.

Run the test and report commands from the `backend` directory:

```powershell
python -m unittest tests.test_benchmark
python -m scripts.run_benchmark
```

The report records the dataset SHA-256, Python/package versions, Git revision,
AI availability, per-sample outcomes, and metrics in `backend/reports/`.
Running without `--static-only` uses the configured Groq reviewer and its
Gemini fallback. `python -m scripts.run_benchmark --static-only` skips provider
requests and labels AI as not run; use it for static-analysis-only validation,
not as an AI benchmark result.
