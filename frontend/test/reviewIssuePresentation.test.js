import assert from 'node:assert/strict';
import test from 'node:test';
import { getBeginnerExplanationRows } from '../src/utils/reviewIssuePresentation.js';

test('beginner explanations use saved details, fall back to review findings, and omit empty rows', () => {
  const rows = getBeginnerExplanationRows({
    title: 'Unsafe lookup',
    explanation: 'The key may not exist.',
    recommendation: 'Check the key before reading it.',
    beginner_explanation: {
      problem: 'The lookup may fail.',
      cause: '',
      impact: 'The program may stop.',
      fix: 'Handle a missing key.',
      example: '',
      concept: 'Safe dictionary access.',
    },
  });

  assert.deepEqual(rows, [
    ['What is the problem?', 'The lookup may fail.'],
    ['Why does it happen?', 'The key may not exist.'],
    ['Why should you care?', 'The program may stop.'],
    ['How can it be fixed?', 'Handle a missing key.'],
    ['Programming concept', 'Safe dictionary access.'],
  ]);
});
