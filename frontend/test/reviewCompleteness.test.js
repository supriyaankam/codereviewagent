import assert from 'node:assert/strict';
import test from 'node:test';
import {
  getAIReviewRetryState,
  getReviewCompleteness,
  getReviewScorePresentation,
} from '../src/utils/reviewCompleteness.js';

test('completed AI and static analysis are shown as a full review', () => {
  const result = {
    analysis_status: 'completed',
    ai_available: true,
    static_supported: true,
    quality_score: { score: 88, metrics: { complexity_measurable: true } },
  };

  assert.deepEqual(getReviewCompleteness(result), {
    reviewStatus: 'full',
    reviewLabel: 'Full Review',
    aiStatus: 'Completed',
  });
  assert.deepEqual(getReviewScorePresentation(result), {
    label: 'Full-review score',
    sources: [
      'Static analysis findings',
      'Grounded AI findings (high confidence only)',
      'Complexity metrics',
    ],
    note: null,
  });
});

test('AI failure is presented as a partial review with a static-only score', () => {
  const result = {
    analysis_status: 'partial',
    ai_available: false,
    ai_failure_category: 'timeout',
    static_supported: true,
    quality_score: { score: 92 },
  };

  assert.equal(getReviewCompleteness(result).reviewLabel, 'Partial Review');
  assert.equal(getReviewCompleteness(result).aiStatus, 'Failed');
  assert.deepEqual(getReviewScorePresentation(result), {
    label: 'Static-analysis-only score',
    sources: ['Static analysis findings'],
    note: 'AI findings were unavailable and did not contribute to this score.',
  });
});

test('rate-limit retry waits for the provider deadline and never retries automatically', () => {
  const deadline = '2026-11-22T12:01:00.000Z';
  const result = {
    ai_available: false,
    ai_failure_category: 'rate_limited',
    ai_retry_after_at: deadline,
  };
  const deadlineMs = Date.parse(deadline);

  assert.equal(getReviewCompleteness(result).aiStatus, 'Unavailable · provider rate limit');
  assert.deepEqual(getAIReviewRetryState(result, deadlineMs - 15_001), {
    visible: true,
    ready: false,
    secondsRemaining: 16,
    hasProviderDeadline: true,
  });
  assert.equal(getAIReviewRetryState(result, deadlineMs).ready, true);
  assert.equal(getAIReviewRetryState({
    ai_available: false,
    ai_failure_category: 'authentication',
  }).visible, false);
});
