import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import {
  getReviewForPage,
  hydrateReviewSession,
} from '../src/services/reviewService.js';
import {
  attachAcceptedAutoFix,
  createReviewRequest,
  createEmptyReviewSession,
  getLanguageStarterTemplate,
  findingIdentity,
  getProposedChangePresentation,
  getReviewPageMode,
  isFixReanalysisClean,
  prepareAutoFixForSource,
} from '../src/utils/reviewPageState.js';

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

test('opening Code Review initializes an empty editor with no displayed results', () => {
  const session = createEmptyReviewSession();

  assert.deepEqual(session.form, { project: '', language: '', code: '' });
  assert.equal(session.result, null);
  assert.equal(session.reviewedCode, '');
  assert.equal(session.sourceChanged, false);
  assert.equal(session.error, '');
});

test('language selection provides a basic starter template', () => {
  assert.equal(
    getLanguageStarterTemplate('C++'),
    '#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n\n  return 0;\n}',
  );
  assert.equal(
    getLanguageStarterTemplate('Python'),
    '',
  );
  assert.equal(getLanguageStarterTemplate('Unknown'), '');
});

test('a fresh Code Review route does not fetch or restore a previous review', async () => {
  let fetchCount = 0;
  globalThis.fetch = async () => {
    fetchCount += 1;
    throw new Error('Fresh review must not request saved review data.');
  };

  const mode = getReviewPageMode(new URLSearchParams());
  const savedReview = await getReviewForPage(
    mode.type === 'saved' ? mode.reviewId : null,
    { getIdToken: async () => 'test-token' },
  );

  assert.deepEqual(mode, { type: 'new' });
  assert.equal(savedReview, null);
  assert.equal(fetchCount, 0);
});

test('clicking a Review History item restores the exact selected review', async () => {
  let requestedUrl;
  globalThis.fetch = async (url) => {
    requestedUrl = url;
    return new Response(JSON.stringify({
      id: 'history-review-42',
      project_name: 'selected-project',
      language: 'Python',
      code: 'print("selected")',
      summary: 'Selected review summary.',
      ai_issues: [{ title: 'Selected finding', line: 1 }],
    }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };

  const mode = getReviewPageMode(
    new URLSearchParams('review_id=history-review-42'),
  );
  const saved = await getReviewForPage(
    mode.type === 'saved' ? mode.reviewId : null,
    { getIdToken: async () => 'test-token' },
  );
  const restored = hydrateReviewSession(saved);

  assert.equal(requestedUrl, '/api/reviews/history-review-42');
  assert.equal(restored.form.project, 'selected-project');
  assert.equal(restored.form.language, 'Python');
  assert.equal(restored.form.code, 'print("selected")');
  assert.equal(restored.result.summary, 'Selected review summary.');
  assert.deepEqual(restored.result.ai_issues, [{ title: 'Selected finding', line: 1 }]);
});

test('New Review clears the previous editor, result, and source state', () => {
  const previousSession = {
    form: { project: 'old-project', language: 'Python', code: 'old()' },
    reviewedCode: 'old()',
    result: { review_id: 'old-review' },
    sourceChanged: true,
    error: 'Old error',
  };
  const newSession = createEmptyReviewSession();

  assert.notDeepEqual(newSession, previousSession);
  assert.deepEqual(newSession.form, { project: '', language: '', code: '' });
  assert.equal(newSession.result, null);
  assert.equal(newSession.reviewedCode, '');
  assert.equal(newSession.sourceChanged, false);
  assert.equal(newSession.error, '');
});

test('accepted Auto-Fix submits updated source and retains only fresh findings', () => {
  const updatedCode = 'def parse(value=None):\n    return value\n';
  const request = createReviewRequest({
    userId: 'user-1',
    projectName: '  parser  ',
    language: 'Python',
    code: updatedCode,
  });

  const resolved = {
    title: 'Mutable default argument',
    category: 'quality',
    line: 1,
  };
  const stillPresent = {
    title: 'Use of eval()',
    category: 'security',
    line: 3,
    source: 'ast',
  };
  const freshReview = {
    review_id: 'new-review',
    code: updatedCode,
    ai_issues: [],
    static_issues: [stillPresent],
  };
  const acceptedFix = {
    original_code: 'def parse(value=[]):\n    return eval(value)\n',
    fixed_code: updatedCode,
    accepted: true,
  };
  const result = attachAcceptedAutoFix(
    freshReview,
    acceptedFix,
    [resolved, stillPresent],
  );

  assert.equal(request.code, updatedCode);
  assert.equal(request.project_name, 'parser');
  assert.equal(result.review_id, 'new-review');
  assert.deepEqual(result.static_issues, [stillPresent]);
  assert.equal(result.auto_fix.original_code, acceptedFix.original_code);
  assert.equal(result.auto_fix.fixed_code, updatedCode);
  assert.deepEqual(result.auto_fix.reanalysis.issues, [stillPresent]);
  assert.deepEqual(
    result.auto_fix.ineffective_finding_keys,
    [findingIdentity(stillPresent)],
  );
});

test('Auto-Fix is not shown as clean when re-analysis did not verify the selected fix', () => {
  const base = {
    reanalysis: { supported: true, issues: [] },
    validation: { status: 'partial', message: 'The finding could not be independently checked.' },
  };

  assert.equal(isFixReanalysisClean(base), false);
  assert.equal(isFixReanalysisClean({
    ...base,
    validation: { status: 'passed' },
  }), true);
  assert.equal(isFixReanalysisClean({
    ...base,
    reanalysis: { supported: true, issues: [{ title: 'Remaining issue' }] },
    validation: { status: 'passed' },
  }), false);
});

test('proposed change hunks remain distinct from independently verified fixes', () => {
  const hunk = {
    line: 2,
    original: 'value = 0',
    fixed: 'value = 1',
    reason: 'Derived from the exact source diff.',
  };
  const presentation = getProposedChangePresentation({
    proposed_changes: [hunk],
    changes: [],
  });

  assert.equal(presentation.count, 1);
  assert.deepEqual(presentation.hunks, [hunk]);
  assert.equal(presentation.hunks[0].line, 2);
  assert.equal(presentation.hunks[0].original, 'value = 0');
  assert.equal(presentation.hunks[0].fixed, 'value = 1');
  assert.equal(presentation.verificationInconclusive, true);

  assert.equal(getProposedChangePresentation({
    proposed_changes: [hunk],
    changes: [{ issue: 'Resolved finding', change: 'Verified by analysis.' }],
  }).verificationInconclusive, false);
});

test('identical saved Auto-Fix is shown as no changes and cannot claim validation passed', () => {
  const source = 'value = 1\n';
  const prepared = prepareAutoFixForSource({
    original_code: 'value = 0\n',
    fixed_code: source,
    changes: [{ issue: 'Old finding', change: 'Old correction' }],
    proposed_changes: [{
      line: 1,
      original: 'value = 0',
      fixed: 'value = 1',
      reason: 'Stale proposal.',
    }],
    change_count: 1,
    accepted: true,
    validation: { status: 'passed', message: 'Old source validation.' },
  }, source);

  assert.equal(prepared.no_changes, true);
  assert.equal(prepared.already_applied, true);
  assert.deepEqual(prepared.changes, []);
  assert.deepEqual(prepared.proposed_changes, []);
  assert.equal(prepared.change_count, 0);
  assert.equal(prepared.validation.status, 'no_changes');
  assert.equal(prepared.validation.passed, false);
  assert.doesNotMatch(prepared.validation.message, /resolved/i);
});

test('stale saved Auto-Fix from a different source version is not actionable', () => {
  const prepared = prepareAutoFixForSource({
    original_code: 'old source\n',
    fixed_code: 'old correction\n',
    accepted: false,
  }, 'new source\n');

  assert.equal(prepared, null);
});

test('genuine source-changing proposal remains available for review', () => {
  const prepared = prepareAutoFixForSource({
    original_code: 'value = 0\n',
    fixed_code: 'value = 1\n',
    changes: [{ issue: 'Bad value', change: 'Corrected value' }],
    accepted: false,
  }, 'value = 0\n');

  assert.equal(prepared.no_changes, false);
  assert.equal(prepared.original_code, 'value = 0\n');
  assert.equal(prepared.fixed_code, 'value = 1\n');
});

test('ambiguous language confirmation is sent only after explicit confirmation', () => {
  const request = createReviewRequest({
    userId: 'user-1',
    projectName: 'demo',
    language: 'JavaScript',
    code: 'const count: number = 1;',
  });
  const confirmedRequest = createReviewRequest({
    userId: 'user-1',
    projectName: 'demo',
    language: 'JavaScript',
    code: 'const count: number = 1;',
    languageConfirmed: true,
  });

  assert.equal(Object.hasOwn(request, 'language_confirmed'), false);
  assert.equal(confirmedRequest.language_confirmed, true);
});
