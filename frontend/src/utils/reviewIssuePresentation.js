export function getBeginnerExplanationRows(issue) {
  return [
    ['What is the problem?', issue.beginner_explanation?.problem || issue.title],
    ['Why does it happen?', issue.beginner_explanation?.cause || issue.explanation || issue.description],
    ['Why should you care?', issue.beginner_explanation?.impact || issue.explanation || issue.description],
    ['How can it be fixed?', issue.beginner_explanation?.fix || issue.recommendation],
    ['Example', issue.beginner_explanation?.example],
    ['Programming concept', issue.beginner_explanation?.concept],
  ].filter(([, value]) => value);
}
