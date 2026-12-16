export function getComplexityLabel(metrics) {
  return metrics?.complexity_description || 'Cyclomatic complexity is unavailable for this review.';
}

export function getScoreBreakdownExplanation() {
  return 'A score of 100 means the configured checks returned no eligible findings or complexity penalties; it is not a probability, certification, or proof that the code is bug-free. The overall score subtracts all finding and complexity penalties from 100 and floors the result at 0. Each category score shows only the penalties assigned to that category, also floored at 0, so category scores do not average to the overall score.';
}
