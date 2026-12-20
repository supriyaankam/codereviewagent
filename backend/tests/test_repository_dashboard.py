import unittest
from datetime import datetime, timedelta, timezone

from app.services.repository_dashboard import aggregate_repository_findings


class RepositoryDashboardTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)
        self.repositories = [
            {"repository_id": "101", "full_name": "acme/api"},
            {"repository_id": "202", "full_name": "acme/web"},
        ]

    def finding(self, **overrides):
        return {
            "repository_id": "101",
            "review_id": "review-1",
            "file_path": "src\\main.py",
            "rule_id": "bug.null-deref",
            "title": "Potential null dereference",
            "description": "A nullable value is dereferenced.",
            "line": 12,
            "severity": "warning",
            "created_at": self.now,
            **overrides,
        }

    def test_duplicates_within_review_are_deduplicated_but_other_reviews_count(self):
        findings = [
            self.finding(),
            self.finding(source="ai"),
            self.finding(review_id="review-2"),
        ]

        result = aggregate_repository_findings(
            self.repositories,
            findings,
            now=self.now,
        )

        self.assertEqual(result["total_findings"], 2)
        self.assertEqual(result["severity_counts"]["warning"], 2)
        self.assertEqual(result["hotspots"][0]["file_path"], "src/main.py")
        self.assertEqual(result["hotspots"][0]["total_findings"], 2)

    def test_window_includes_exact_boundaries_and_excludes_outside_timestamps(self):
        findings = [
            self.finding(created_at=self.now - timedelta(days=30)),
            self.finding(review_id="review-end", created_at=self.now),
            self.finding(review_id="review-old", created_at=self.now - timedelta(days=30, microseconds=1)),
            self.finding(review_id="review-future", created_at=self.now + timedelta(microseconds=1)),
        ]

        result = aggregate_repository_findings(
            self.repositories,
            findings,
            now=self.now,
        )

        self.assertEqual(result["total_findings"], 2)
        self.assertEqual(result["window_start"], "2026-01-01T12:00:00Z")
        self.assertEqual(result["window_end"], "2026-01-31T12:00:00Z")

    def test_empty_repository_list_returns_empty_metrics(self):
        result = aggregate_repository_findings([], [self.finding()], now=self.now)

        self.assertEqual(result["total_findings"], 0)
        self.assertEqual(result["repositories"], [])
        self.assertEqual(result["hotspots"], [])
        self.assertEqual(result["severity_counts"]["warning"], 0)

    def test_hotspots_are_grouped_by_repository_and_path_and_limited_to_five(self):
        findings = []
        for repository_id in ("101", "202"):
            for index in range(4):
                findings.append(self.finding(
                    repository_id=repository_id,
                    review_id=f"{repository_id}-review-{index}",
                    file_path=f"src/file-{index}.py",
                    line=index + 1,
                    rule_id=f"rule-{index}",
                    severity="critical" if index == 0 else "info",
                ))

        result = aggregate_repository_findings(
            self.repositories,
            findings,
            now=self.now,
        )

        self.assertEqual(result["total_findings"], 8)
        self.assertEqual(len(result["hotspots"]), 5)
        self.assertEqual(
            {(item["repository_id"], item["file_path"]) for item in result["hotspots"]},
            {
                ("101", "src/file-0.py"),
                ("101", "src/file-1.py"),
                ("101", "src/file-2.py"),
                ("101", "src/file-3.py"),
                ("202", "src/file-0.py"),
            },
        )
        self.assertEqual(result["hotspots"][0]["severity_counts"]["critical"], 1)

    def test_naive_timestamps_are_interpreted_as_utc(self):
        result = aggregate_repository_findings(
            self.repositories,
            [self.finding(created_at=self.now.replace(tzinfo=None))],
            now=self.now,
        )

        self.assertEqual(result["total_findings"], 1)

    def test_each_repository_has_its_own_top_five_hotspot_files(self):
        findings = [
            self.finding(
                repository_id=repository_id,
                review_id=f"{repository_id}-review-{index}",
                file_path=f"src/{repository_id}-{index}.py",
                rule_id=f"rule-{repository_id}-{index}",
                line=index + 1,
            )
            for repository_id in ("101", "202")
            for index in range(7)
        ]

        result = aggregate_repository_findings(
            self.repositories,
            findings,
            now=self.now,
        )

        self.assertEqual(len(result["hotspots"]), 5)
        self.assertEqual(
            {item["repository_id"]: len(item["hotspots"]) for item in result["repositories"]},
            {"101": 5, "202": 5},
        )
        self.assertTrue(all(
            hotspot["repository_id"] == repository["repository_id"]
            for repository in result["repositories"]
            for hotspot in repository["hotspots"]
        ))


if __name__ == "__main__":
    unittest.main()
