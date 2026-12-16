import assert from 'node:assert/strict';
import test from 'node:test';
import {
  getComplexityLabel,
  getScoreBreakdownExplanation,
} from '../src/utils/qualityScorePresentation.js';

test('quality score presentation uses selected-language complexity detail and explains aggregate scoring', () => {
  const cDescription = 'Cyclomatic complexity is not measured for C reviews.';

  assert.equal(getComplexityLabel({ complexity_description: cDescription }), cDescription);
  assert.match(getScoreBreakdownExplanation(), /not a probability|certification/i);
  assert.match(getScoreBreakdownExplanation(), /floors the result at 0/);
  assert.match(getScoreBreakdownExplanation(), /do not average/i);
});
