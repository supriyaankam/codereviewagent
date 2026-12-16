export function createEmptyReviewSession() {
  return {
    form: { project: '', language: '', code: '' },
    reviewedCode: '',
    result: null,
    sourceChanged: false,
    error: '',
  };
}

export function getReviewPageMode(searchParams) {
  const reviewId = searchParams.get('review_id');
  return reviewId ? { type: 'saved', reviewId } : { type: 'new' };
}

export function createReviewRequest({
  userId,
  projectName,
  language,
  code,
  languageConfirmed = false,
}) {
  const request = {
    user_id: userId,
    project_id: 'global',
    project_name: projectName.trim(),
    language,
    code,
  };
  if (languageConfirmed) request.language_confirmed = true;
  return request;
}

export function findingIdentity(issue) {
  const title = String(issue?.title || '')
    .replace(/^\[[^\]]+\]\s*/, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
  const category = String(issue?.category || '').trim().toLowerCase();
  const rule = String(issue?.rule_id || issue?.standard_id || issue?.rule || '')
    .trim()
    .toLowerCase();
  if (!title && !rule) return null;
  const path = String(issue?.file_path || issue?.path || issue?.filename || '')
    .trim()
    .replace(/\\/g, '/')
    .replace(/\/+/g, '/');
  const location = [
    issue?.line ?? issue?.line_number ?? issue?.start_line ?? 0,
    issue?.column ?? issue?.start_column ?? 0,
    issue?.end_line ?? 0,
    issue?.end_column ?? 0,
  ].map((value) => {
    const number = Number(value);
    return Number.isInteger(number) && number > 0 ? number : 0;
  });
  return JSON.stringify([
    path,
    category,
    rule ? `rule:${rule}` : `title:${title}`,
    ...location,
  ]);
}

export function isFixReanalysisClean(fixResult) {
  return Boolean(
    fixResult
    && fixResult.reanalysis?.supported
    && fixResult.validation?.status === 'passed'
    && Array.isArray(fixResult.reanalysis.issues)
    && fixResult.reanalysis.issues.length === 0,
  );
}

export function getProposedChangePresentation(fixResult) {
  const hunks = Array.isArray(fixResult?.proposed_changes)
    ? fixResult.proposed_changes
    : [];
  const verifiedChanges = Array.isArray(fixResult?.changes)
    ? fixResult.changes
    : [];
  return {
    count: hunks.length,
    hunks,
    verificationInconclusive: hunks.length > 0 && verifiedChanges.length === 0,
  };
}

export function prepareAutoFixForSource(autoFix, sourceCode) {
  if (
    !autoFix
    || typeof autoFix !== 'object'
    || typeof sourceCode !== 'string'
    || typeof autoFix.fixed_code !== 'string'
    || typeof autoFix.original_code !== 'string'
  ) {
    return null;
  }

  if (autoFix.fixed_code === sourceCode) {
    const alreadyAccepted = autoFix.accepted === true;
    return {
      ...autoFix,
      original_code: sourceCode,
      fixed_code: sourceCode,
      changes: [],
      proposed_changes: [],
      change_count: 0,
      no_changes: true,
      already_applied: alreadyAccepted,
      summary: alreadyAccepted
        ? 'This reviewed source already contains the previously accepted proposal.'
        : 'The proposal does not change the submitted source.',
      validation: {
        ...(autoFix.validation || {}),
        status: 'no_changes',
        passed: false,
        message: alreadyAccepted
          ? 'No new change is needed for this source version.'
          : 'No source change was made; no finding is reported as fixed.',
      },
    };
  }

  if (autoFix.original_code !== sourceCode) return null;
  return { ...autoFix, no_changes: false, already_applied: false };
}

export function attachAcceptedAutoFix(review, autoFix, attemptedFindings = []) {
  const remaining = [...(review.ai_issues || []), ...(review.static_issues || [])];
  const remainingIdentities = new Set(remaining.map(findingIdentity));
  const ineffectiveFindingKeys = [...new Set(
    attemptedFindings
      .map(findingIdentity)
      .filter((identity) => identity !== null && remainingIdentities.has(identity)),
  )];
  return {
    ...review,
    auto_fix: {
      ...autoFix,
      ineffective_finding_keys: ineffectiveFindingKeys,
      reanalysis: {
        issues: review.static_issues || [],
        summary: review.static_summary,
        supported: review.static_supported,
        language: review.language,
        has_syntax_error: review.static_metadata?.has_syntax_error,
      },
    },
  };
}
