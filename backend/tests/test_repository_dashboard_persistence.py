import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app.services import firebase_service


class _Document:
    def __init__(self, document_id):
        self.id = document_id
        self.data = {}

    def set(self, data):
        self.data = dict(data)

    def to_dict(self):
        return dict(self.data)


class _Query:
    def __init__(self, collection, field=None, expected=None):
        self.collection = collection
        self.field = field
        self.expected = expected

    def where(self, field, _operator, expected):
        return _Query(self.collection, field, expected)

    def stream(self):
        values = self.collection.documents.values()
        if self.field is not None:
            values = (
                document for document in values
                if document.data.get(self.field) == self.expected
            )
        return list(values)


class _Collection(_Query):
    def __init__(self):
        super().__init__(self)
        self.documents = {}

    def document(self, document_id):
        return self.documents.setdefault(document_id, _Document(document_id))


class _Database:
    def __init__(self):
        self.collections = {}

    def collection(self, name):
        return self.collections.setdefault(name, _Collection())


class RepositoryDashboardPersistenceTests(unittest.TestCase):
    def test_ingestion_is_owner_scoped_idempotent_per_review_and_preserves_later_reviews(self):
        database = _Database()
        reviewed_at = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)
        finding = {
            "title": "Potential null dereference",
            "description": "A nullable value is dereferenced.",
            "severity": "warning",
            "rule_id": "bug.null-deref",
            "line": 12,
            "file_path": "src/main.py",
            "source": "static",
        }

        with patch.object(firebase_service, "get_db", return_value=database):
            firebase_service.link_github_repository("user-1", "101", "acme/api")
            firebase_service.link_github_repository("user-2", "101", "acme/api")
            stored_first_review = firebase_service.record_github_review_findings(
                repository_id="101",
                full_name="acme/api",
                review_id="run-1:1",
                reviewed_at=reviewed_at,
                pull_number=5,
                head_sha="a" * 40,
                findings=[finding, {**finding, "source": "ai"}],
            )
            firebase_service.record_github_review_findings(
                repository_id="101",
                full_name="acme/api",
                review_id="run-2:1",
                reviewed_at=reviewed_at,
                pull_number=5,
                head_sha="b" * 40,
                findings=[finding],
            )
            user_one = firebase_service.get_repository_dashboard_stats(
                "user-1",
                now=reviewed_at,
            )
            selectable_findings = firebase_service.get_linked_github_findings(
                user_id="user-1",
                repository_id="101",
                pull_number=5,
                head_sha="a" * 40,
            )
            selected = firebase_service.get_linked_github_finding(
                user_id="user-1",
                repository_id="101",
                pull_number=5,
                head_sha="a" * 40,
                file_path="src/main.py",
                selected_finding=selectable_findings[0],
            )
            user_two = firebase_service.get_repository_dashboard_stats(
                "user-2",
                now=reviewed_at,
            )
            other_user = firebase_service.get_repository_dashboard_stats(
                "user-3",
                now=reviewed_at,
            )

        self.assertEqual(stored_first_review, 2)
        self.assertEqual(user_one["total_findings"], 2)
        self.assertEqual(user_two["total_findings"], 2)
        self.assertEqual(other_user["total_findings"], 0)
        self.assertEqual(user_one["repositories"][0]["repository_id"], "101")
        self.assertEqual(len(selectable_findings), 1)
        self.assertEqual(selected["head_sha"], "a" * 40)

    def test_unlinked_repository_findings_are_not_visible(self):
        database = _Database()
        with patch.object(firebase_service, "get_db", return_value=database):
            result = firebase_service.get_repository_dashboard_stats("user-1")

        self.assertEqual(result["repositories"], [])
        self.assertEqual(result["hotspots"], [])


if __name__ == "__main__":
    unittest.main()
