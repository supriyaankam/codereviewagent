# CodeGuard AI R2 Benchmark

- Generated (UTC): 2026-12-19T13:35:22.593584+00:00
- Dataset SHA-256: `21eae7fd6af2e71fa4074247cc13a3193e834f34be49c5318f9983be2e06f346`
- Samples: 60 (30 buggy, 30 clean)
- Benchmark source execution: disabled

## Results

| Approach | TP | FP | TN | FN | Detection rate | False-positive rate |
|---|---:|---:|---:|---:|---:|---:|
| Static analysis only | 21 | 2 | 28 | 9 | 70.0% | 6.7% |
| AI + static (static fallback retained) | 27 | 9 | 21 | 3 | 90.0% | 30.0% |

R2 targets: detection rate >= 70%; false-positive rate <= 25%. Static-only target status: met. AI + static target status: inconclusive_partial_ai_availability.

### AI availability and AI-only metrics

- AI available: 49
- AI unavailable: 11
- AI not run: 0
- Unavailable AI results are excluded from AI-only metrics and are never counted as AI detections. AI + static retains the analyzer findings on fallback.
- AI-only, available samples: TP=7, FP=7, TN=15, FN=20; detection 25.9%; false-positive 31.8%.

### AI line-reference audit

- Status: measured
- Audit denominator (returned AI findings): 18
- Existing, nonblank source lines: 18 (100.0%)
- Invalid line values: 0
- Out-of-range lines: 0
- Blank source lines: 0
- Semantic grounding uses the existing `app.services.ai_reviewer` validator; the benchmark only audits the returned line reference.

## Per-sample outcomes

| Sample | Truth | AI status | Static findings | AI findings | Static match | AI + static match |
|---|---|---|---:|---:|---|---|
| bug-001-zero-division | bug | available | 0 | 1 | no | no |
| bug-002-zero-modulo | bug | available | 0 | 1 | no | no |
| bug-003-eval-input | bug | available | 1 | 0 | yes | yes |
| bug-004-exec-input | bug | available | 1 | 1 | yes | yes |
| bug-005-hardcoded-password | bug | available | 1 | 0 | yes | yes |
| bug-006-hardcoded-api-key | bug | available | 1 | 0 | yes | yes |
| bug-007-sql-injection | bug | available | 1 | 0 | yes | yes |
| bug-008-shell-injection | bug | available | 1 | 0 | yes | yes |
| bug-009-shell-true | bug | available | 3 | 0 | yes | yes |
| bug-010-unsafe-pickle | bug | available | 2 | 0 | yes | yes |
| bug-011-unsafe-yaml | bug | available | 2 | 0 | yes | yes |
| bug-012-weak-password-hash | bug | unavailable | 1 | 0 | yes | yes |
| bug-013-insecure-random-token | bug | available | 1 | 0 | yes | yes |
| bug-014-path-traversal | bug | available | 0 | 1 | no | yes |
| bug-015-insecure-temp-file | bug | unavailable | 3 | 0 | yes | yes |
| bug-016-swallowed-exception | bug | available | 2 | 0 | yes | yes |
| bug-017-mutable-default | bug | available | 2 | 0 | yes | yes |
| bug-018-missing-return | bug | available | 1 | 0 | yes | yes |
| bug-019-off-by-one | bug | available | 0 | 1 | no | yes |
| bug-020-remove-while-iterating | bug | available | 0 | 1 | no | yes |
| bug-021-identity-string | bug | available | 1 | 0 | yes | yes |
| bug-022-float-equality | bug | available | 0 | 1 | no | yes |
| bug-023-unclosed-file | bug | available | 1 | 1 | yes | yes |
| bug-024-request-no-timeout | bug | available | 2 | 0 | yes | yes |
| bug-025-tls-verification-disabled | bug | available | 3 | 0 | yes | yes |
| bug-026-bare-except | bug | unavailable | 5 | 0 | yes | yes |
| bug-027-list-alias | bug | available | 0 | 1 | no | yes |
| bug-028-return-in-finally | bug | available | 2 | 0 | yes | yes |
| bug-029-recursion-without-base-case | bug | available | 0 | 1 | no | yes |
| bug-030-unchecked-index | bug | available | 0 | 1 | no | no |
| clean-001-safe-average | clean | available | 0 | 0 | no | no |
| clean-002-safe-modulo | clean | available | 0 | 1 | no | yes |
| clean-003-literal-expression-parser | clean | available | 0 | 1 | no | yes |
| clean-004-constant-expression | clean | available | 0 | 0 | no | no |
| clean-005-configured-password | clean | unavailable | 0 | 0 | no | no |
| clean-006-configured-api-key | clean | available | 0 | 0 | no | no |
| clean-007-parameterized-query | clean | unavailable | 0 | 0 | no | no |
| clean-008-fixed-command | clean | available | 3 | 0 | yes | yes |
| clean-009-list-arguments | clean | unavailable | 3 | 0 | yes | yes |
| clean-010-json-deserialization | clean | unavailable | 0 | 0 | no | no |
| clean-011-safe-yaml-loader | clean | unavailable | 0 | 0 | no | no |
| clean-012-password-hash-interface | clean | unavailable | 0 | 0 | no | no |
| clean-013-cryptographic-token | clean | available | 0 | 0 | no | no |
| clean-014-contained-path | clean | available | 0 | 1 | no | yes |
| clean-015-secure-temp-file | clean | available | 0 | 0 | no | no |
| clean-016-visible-exception | clean | available | 0 | 0 | no | no |
| clean-017-independent-default | clean | available | 0 | 0 | no | no |
| clean-018-returned-discount | clean | available | 0 | 0 | no | no |
| clean-019-full-iteration | clean | available | 0 | 1 | no | yes |
| clean-020-filter-copy | clean | available | 0 | 1 | no | yes |
| clean-021-value-string-comparison | clean | available | 0 | 1 | no | yes |
| clean-022-tolerant-float-check | clean | unavailable | 0 | 0 | no | no |
| clean-023-managed-file | clean | available | 0 | 0 | no | no |
| clean-024-request-timeout | clean | available | 0 | 0 | no | no |
| clean-025-verified-tls | clean | available | 0 | 0 | no | no |
| clean-026-specific-exception | clean | available | 0 | 0 | no | no |
| clean-027-independent-backup | clean | available | 0 | 0 | no | no |
| clean-028-finally-cleanup | clean | available | 0 | 1 | no | yes |
| clean-029-terminating-recursion | clean | available | 0 | 0 | no | no |
| clean-030-checked-index | clean | unavailable | 0 | 0 | no | no |

## Reproduction

Run from `backend` with `python -m scripts.run_benchmark`. This calls the configured AI reviewer and may use Groq, then Gemini fallback.
