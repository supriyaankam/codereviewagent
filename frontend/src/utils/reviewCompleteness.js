const RETRYABLE_AI_FAILURES = new Set([
  'api_error',
  'response_empty',
  'response_invalid',
  'response_json',
  'response_schema',
  'response_structure',
  'response_ungrounded',
  'timeout',
  'unexpected_error',
]);

export function getReviewCompleteness(result = {}) {
  const analysisStatus = result.analysis_status;
  const aiAvailable = result.ai_available;
  const staticSupported = result.static_supported;

  let reviewStatus = 'unknown';
  if (analysisStatus === 'failed' || (aiAvailable === false && staticSupported === false)) {
    reviewStatus = 'failed';
  } else if (analysisStatus === 'partial' || aiAvailable === false || staticSupported === false) {
    reviewStatus = 'partial';
  } else if (aiAvailable === true && staticSupported === true) {
    reviewStatus = 'full';
  }

  const failureCategory = result.ai_failure_category;
  let aiStatus = 'Not recorded';
  if (aiAvailable === true) {
    aiStatus = 'Completed';
  } else if (aiAvailable === false && failureCategory === 'rate_limited') {
    aiStatus = 'Unavailable · provider rate limit';
  } else if (aiAvailable === false && ['not_configured', 'authentication'].includes(failureCategory)) {
    aiStatus = 'Unavailable';
  } else if (aiAvailable === false) {
    aiStatus = 'Failed';
  }

  return {
    reviewStatus,
    reviewLabel: {
      full: 'Full Review',
      partial: 'Partial Review',
      failed: 'Review Failed',
      unknown: 'Review status not recorded',
    }[reviewStatus],
    aiStatus,
  };
}

export function getAIReviewRetryState(result = {}, now = Date.now()) {
  const retryable = result.ai_available === false && (
    result.ai_failure_category === 'rate_limited'
    || RETRYABLE_AI_FAILURES.has(result.ai_failure_category)
  );
  const parsedDeadline = Date.parse(result.ai_retry_after_at || '');
  const retryAt = Number.isFinite(parsedDeadline) ? parsedDeadline : null;
  const secondsRemaining = retryAt === null
    ? 0
    : Math.max(0, Math.ceil((retryAt - now) / 1000));

  return {
    visible: retryable,
    ready: retryable && secondsRemaining === 0,
    secondsRemaining,
    hasProviderDeadline: retryAt !== null,
  };
}

export function getReviewScorePresentation(result = {}) {
  if (!result.quality_score) return null;
  const { reviewStatus } = getReviewCompleteness(result);
  const sources = [];
  if (result.static_supported === true) sources.push('Static analysis findings');
  if (result.ai_available === true) {
    sources.push('Grounded AI findings (high confidence only)');
  }
  if (result.quality_score.metrics?.complexity_measurable) {
    sources.push('Complexity metrics');
  }

  return {
    label: reviewStatus === 'full'
      ? 'Full-review score'
      : result.ai_available === false
        ? 'Static-analysis-only score'
        : 'Partial-review score',
    sources,
    note: result.ai_available === false
      ? 'AI findings were unavailable and did not contribute to this score.'
      : null,
  };
}
