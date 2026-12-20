import unittest
from unittest.mock import patch

from app.services.github_pr_review import review_changed_files


class GitHubPRReviewFindingTests(unittest.TestCase):
    def test_persisted_findings_match_inline_findings_and_keep_repository_path(self):
        issue = {
            "title": "Potential bug",
            "description": "This value may be invalid.",
            "recommendation": "Validate the value before use.",
            "severity": "warning",
            "category": "quality",
            "rule_id": "quality.invalid-value",
            "line": 1,
        }
        static_result = {
            "supported": True,
            "issues": [issue],
            "message": "",
        }
        ai_result = {
            "issues": [],
            "ai_available": False,
            "summary": "",
            "overall_risk": "info",
        }

        with patch(
            "app.services.github_pr_review.analyze_code",
            return_value=static_result,
        ), patch(
            "app.services.github_pr_review.run_ai_review",
            return_value=ai_result,
        ), patch(
            "app.services.github_pr_review.calculate_project_quality_score",
            return_value={"score": 90},
        ):
            result = review_changed_files([{
                "path": "src/example.py",
                "content": "print('bad')\n",
                "patch": "@@ -0,0 +1 @@\n+print('bad')",
                "status": "modified",
            }])

        self.assertEqual(len(result["inline_comments"]), 1)
        self.assertEqual(len(result["persisted_findings"]), 1)
        persisted = result["persisted_findings"][0]
        self.assertEqual(persisted["file_path"], "src/example.py")
        self.assertEqual(persisted["source"], "static")
        self.assertEqual(persisted["rule_id"], "quality.invalid-value")


if __name__ == "__main__":
    unittest.main()
