import assert from 'node:assert/strict';
import test from 'node:test';
import {
  fixedCodeFilename,
  isVerifiedAcceptedFix,
  isVerifiedAcceptedProjectFile,
  normalizeAutoFixResult,
} from '../src/utils/autoFixResult.js';

function response(proposed, extra = {}) {
  return {
    original_code: 'incorrect server baseline',
    fixed_code: proposed,
    changes: [],
    change_count: 0,
    ...extra,
  };
}

test('identical proposal has no reported changes', () => {
  const result = normalizeAutoFixResult(
    response('one\n', { proposal_status: 'unchanged' }),
    'one\n',
  );

  assert.equal(result.original_code, 'one\n');
  assert.deepEqual(result.changes, []);
  assert.equal(result.change_count, 0);
  assert.equal(result.proposal_status, 'unchanged');
});

test('rejected proposal remains distinguishable from an unchanged proposal', () => {
  const result = normalizeAutoFixResult(
    response('one\n', {
      proposal_status: 'rejected',
      error: 'Source alignment validation rejected the proposal.',
    }),
    'one\n',
  );

  assert.equal(result.change_count, 0);
  assert.equal(result.proposal_status, 'rejected');
  assert.match(result.error, /Source alignment validation rejected/);
});

test('verification states are preserved for the UI', () => {
  const verified = normalizeAutoFixResult(
    response('two\n', { proposal_status: 'verified' }),
    'one\n',
  );
  const inconclusive = normalizeAutoFixResult(
    response('two\n', { proposal_status: 'inconclusive' }),
    'one\n',
  );

  assert.equal(verified.proposal_status, 'verified');
  assert.equal(inconclusive.proposal_status, 'inconclusive');
});

test('modified proposal derives change count and diff from submitted baseline', () => {
  const original = 'before\nkeep\n';
  const result = normalizeAutoFixResult(
    response('after\nkeep\n'),
    original,
  );

  assert.equal(result.original_code, original);
  assert.equal(result.change_count, result.changes.length);
  assert.equal(result.change_count, 1);
  assert.deepEqual(result.changes[0], {
    line: 1,
    original: 'before',
    fixed: 'after',
    reason: 'Derived from the displayed source comparison.',
  });
});

test('multiple separated edits remain separate displayed change groups', () => {
  const original = 'first\nkeep\nthird\n';
  const result = normalizeAutoFixResult(
    response('fixed first\nkeep\nfixed third\n'),
    original,
  );

  assert.equal(result.change_count, 2);
  assert.deepEqual(result.changes.map(({ line }) => line), [1, 3]);
});

test('rejects incomplete source fields instead of showing a successful empty diff', () => {
  assert.throws(
    () => normalizeAutoFixResult({ fixed_code: 'corrected' }, undefined),
    /original and proposed source text/,
  );
});

test('download eligibility requires a changed, verified, accepted proposal', () => {
  const verified = {
    original_code: 'before\n',
    fixed_code: 'after\n',
    proposal_status: 'verified',
    validation: { status: 'passed' },
    review_decision: 'accepted',
  };
  assert.equal(isVerifiedAcceptedFix(verified), true);
  assert.equal(isVerifiedAcceptedFix({ ...verified, review_decision: 'rejected' }), false);
  assert.equal(isVerifiedAcceptedFix({ ...verified, proposal_status: 'inconclusive' }), false);
  assert.equal(isVerifiedAcceptedFix({ ...verified, validation: { status: 'unverified' } }), false);
  assert.equal(isVerifiedAcceptedFix({ ...verified, fixed_code: 'before\n' }), false);
});

test('project download eligibility requires a validated proposal and explicit apply', () => {
  const applied = {
    accepted: true,
    validation: { status: 'passed', passed: true },
  };
  assert.equal(isVerifiedAcceptedProjectFile(applied), true);
  assert.equal(isVerifiedAcceptedProjectFile({ ...applied, accepted: false }), false);
  assert.equal(isVerifiedAcceptedProjectFile({
    accepted: true,
    validation: { status: 'unverified', passed: null },
  }), false);
});

test('fixed filename uses selected language extension and a safe original stem', () => {
  assert.equal(fixedCodeFilename('src\\PaymentService.java', 'Java'), 'fixed_PaymentService.java');
  assert.equal(fixedCodeFilename('dangerous?.txt', 'C++'), 'fixed_dangerous_.cpp');
  assert.equal(fixedCodeFilename('module.tsx', 'TypeScript'), 'fixed_module.tsx');
  assert.equal(fixedCodeFilename('sample.py', 'Other'), null);
});
