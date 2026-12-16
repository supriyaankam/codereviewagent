"""
Comprehensive regression test suite for C++ code review and quality scoring.

Covers:
  - Correct C++ programs without false-positive findings
  - Genuine runtime and logical error categories
  - Edge cases: guarded containers, guarded pointers, loops, arithmetic
  - AI unavailable / rejected review scenarios (api_error, response_schema, response_ungrounded, rate_limit)
  - Quality score calculation, category scores, and deduplication
"""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from app.analyzers.base import Category, Severity
from app.analyzers.cpp_analyzer import analyze_cpp
from app.services.ai_reviewer import _NON_SYMBOL_REFERENCES, _issue_references_source, run_ai_review
from app.services.code_analyzer import analyze_code
from app.services.quality_score import calculate_quality_score


class CppAnalysisCleanProgramsTests(unittest.TestCase):
    """Clean C++ programs must receive ZERO false-positive static findings."""

    def test_clean_basic_arithmetic_and_function(self):
        code = """
#include <iostream>

int add(int a, int b) {
    return a + b;
}

int main() {
    int x = 5;
    int y = 10;
    int sum = add(x, y);
    std::cout << "Sum: " << sum << std::endl;
    return 0;
}
"""
        issues = analyze_cpp(code)
        self.assertEqual(issues, [])

    def test_clean_array_and_loop_traversal(self):
        code = """
#include <iostream>

void process_array() {
    int arr[5] = {10, 20, 30, 40, 50};
    int total = 0;
    for (int i = 0; i < 5; ++i) {
        total += arr[i];
    }
    std::cout << total << std::endl;
}
"""
        issues = analyze_cpp(code)
        self.assertEqual(issues, [])

    def test_clean_pointer_usage_and_null_guards(self):
        code = """
#include <iostream>

void safe_pointer_access() {
    int value = 42;
    int* p = &value;
    *p = 100;

    int* maybe_null = nullptr;
    if (maybe_null != nullptr) {
        *maybe_null = 200;
    }

    int* another = nullptr;
    if (another) {
        std::cout << *another << std::endl;
    }
}
"""
        issues = analyze_cpp(code)
        self.assertEqual(issues, [])

    def test_clean_container_lifecycle_and_guarded_access(self):
        code = """
#include <iostream>
#include <vector>
#include <string>

void safe_vector_usage() {
    std::vector<int> numbers;
    numbers.push_back(1);
    numbers.push_back(2);
    std::cout << numbers.front() << numbers.back() << numbers[0] << std::endl;

    std::vector<std::string> words;
    if (!words.empty()) {
        std::cout << words.front() << std::endl;
    }

    int avg = words.empty() ? 0 : 100 / words.size();
    std::cout << avg << std::endl;
}
"""
        issues = analyze_cpp(code)
        self.assertEqual(issues, [])

    def test_clean_function_returns_and_references(self):
        code = """
#include <string>

int get_positive(int x) {
    if (x > 0) {
        return x;
    } else {
        return 0;
    }
}

int& get_element(int* arr, int index) {
    return arr[index];
}

const std::string& get_name(const std::string& name) {
    return name;
}

int main() {
    return 0;
}
"""
        issues = analyze_cpp(code)
        self.assertEqual(issues, [])


class CppAnalysisCorrectnessErrorsTests(unittest.TestCase):
    """C++ programs with genuine correctness and runtime bugs must be detected."""

    def test_detects_out_of_bounds_fixed_array(self):
        code = """
void f() {
    int arr[5];
    arr[5] = 42;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Array index out of bounds" and i.line == 4 for i in issues))
        issue = next(i for i in issues if i.title == "Array index out of bounds")
        self.assertEqual(issue.severity, Severity.error)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_negative_array_index(self):
        code = """
void f() {
    int arr[10];
    arr[-1] = 99;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any("negative" in i.title.lower() for i in issues))

    def test_detects_std_array_out_of_bounds(self):
        code = """
#include <array>
void f() {
    std::array<int, 4> a;
    a[4] = 100;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Array index out of bounds" and i.line == 5 for i in issues))

    def test_detects_off_by_one_loop_condition_with_size_call(self):
        code = """
#include <vector>
int sum(const std::vector<int>& items) {
    int total = 0;
    for (int i = 0; i <= items.size(); ++i) {
        total += items[i];
    }
    return total;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Off-by-one error in loop condition" for i in issues))
        issue = next(i for i in issues if i.title == "Off-by-one error in loop condition")
        self.assertEqual(issue.severity, Severity.error)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_off_by_one_loop_condition_with_fixed_array_size(self):
        code = """
void f() {
    int arr[10];
    for (int i = 0; i <= 10; ++i) {
        arr[i] = i;
    }
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Off-by-one error in loop condition" for i in issues))

    def test_detects_off_by_one_loop_using_inferred_array_size_and_constant(self):
        code = """
void f() {
    int values[] = {10, 20, 30, 40, 50};
    int size = 5;
    for (int i = 0; i <= size; ++i) {
        values[i] = i;
    }
}
"""
        issues = analyze_cpp(code)
        issue = next(
            (i for i in issues if i.title == "Off-by-one error in loop condition"),
            None,
        )
        self.assertIsNotNone(issue)
        self.assertEqual(issue.line, 5)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_null_pointer_dereference_nullptr(self):
        code = """
void f() {
    int* ptr = nullptr;
    *ptr = 10;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Null pointer dereference" and i.line == 4 for i in issues))
        issue = next(i for i in issues if i.title == "Null pointer dereference")
        self.assertEqual(issue.severity, Severity.critical)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_null_pointer_arrow_member_access(self):
        code = """
struct Node { int value; };
void f() {
    Node* p = 0;
    p->value = 5;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Null pointer dereference" and i.line == 5 for i in issues))

    def test_detects_assignment_in_conditional(self):
        code = """
void f(int x) {
    if (x = 0) {
        // bug
    }
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Assignment in condition expression" for i in issues))
        issue = next(i for i in issues if i.title == "Assignment in condition expression")
        self.assertEqual(issue.severity, Severity.error)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_reversed_difference_update_from_numeric_guard(self):
        examples = (
            (
                "int adjust(int limit, int amount) {\n"
                "    if (amount <= limit) {\n"
                "        limit = amount - limit;\n"
                "    }\n"
                "    return limit;\n"
                "}\n",
                3,
            ),
            (
                "class Capacity {\n"
                "    double available;\n"
                "public:\n"
                "    void consume(double requested) {\n"
                "        if (requested <= available) {\n"
                "            available = requested - available;\n"
                "        }\n"
                "    }\n"
                "};\n",
                6,
            ),
            (
                "int difference(int first, int second) {\n"
                "    if (first < second) {\n"
                "        return 0;\n"
                "    } else {\n"
                "        first = second - first;\n"
                "    }\n"
                "    return first;\n"
                "}\n",
                5,
            ),
            (
                "class Reservoir {\n"
                "    unsigned int remaining;\n"
                "public:\n"
                "    void reduce(unsigned int delta) {\n"
                "        if (delta > 0 && delta <= this->remaining) {\n"
                "            this->remaining = delta - this->remaining;\n"
                "        }\n"
                "    }\n"
                "};\n",
                6,
            ),
            (
                "#include <cstddef>\n"
                "std::size_t resize_value(std::size_t capacity, std::size_t step) {\n"
                "    if ((step <= capacity) && step > 0) {\n"
                "        capacity = step - capacity;\n"
                "    }\n"
                "    return capacity;\n"
                "}\n",
                4,
            ),
        )

        for code, expected_line in examples:
            with self.subTest(code=code):
                findings = [
                    issue for issue in analyze_cpp(code)
                    if issue.title == "State update reverses a guarded difference"
                ]

                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].line, expected_line)
                self.assertEqual(findings[0].category, Category.correctness)
                self.assertEqual(findings[0].severity, Severity.warning)

    def test_guarded_difference_rule_preserves_consistent_and_overloaded_code(self):
        code = """
int consume(int total, int used) {
    if (total >= used) {
        total = total - used;
    }
    return total;
}

int positive_difference(int smaller, int larger) {
    if (smaller < larger) {
        larger = larger - smaller;
    }
    return larger;
}

int compound_guard(int capacity, int amount) {
    if (amount > 0 && amount <= capacity) {
        capacity = capacity - amount;
    }
    return capacity;
}

int unrelated_target(int greater, int lesser) {
    int result = 0;
    if (greater >= lesser) {
        result = lesser - greater;
    }
    return result;
}

struct Quantity {
    bool operator>=(const Quantity&) const;
    Quantity operator-(const Quantity&) const;
};

Quantity custom_difference(Quantity left, Quantity right) {
    if (left >= right) {
        left = right - left;
    }
    return left;
}
"""

        self.assertFalse(any(
            issue.title == "State update reverses a guarded difference"
            for issue in analyze_cpp(code)
        ))

    def test_detects_uninitialized_primitive_variable(self):
        code = """
int f() {
    int uninit;
    return uninit + 5;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Use of uninitialized variable" for i in issues))
        issue = next(i for i in issues if i.title == "Use of uninitialized variable")
        self.assertEqual(issue.severity, Severity.error)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_missing_return_in_non_void_function(self):
        code = """
int compute(int a) {
    if (a > 10) {
        return a * 2;
    }
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any("Missing return" in i.title for i in issues))

    def test_detects_empty_container_front_access(self):
        code = """
#include <vector>
void f() {
    std::vector<int> empty_vec;
    int val = empty_vec.front();
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Accessing element of empty container" for i in issues))

    def test_detects_empty_container_subscript_access(self):
        code = """
#include <vector>
void f() {
    std::vector<int> empty_vec;
    int val = empty_vec[0];
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Accessing element of empty container" for i in issues))

    def test_detects_returning_address_of_local_variable(self):
        code = """
int* get_dangling() {
    int local_num = 42;
    return &local_num;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Returning address of local variable" for i in issues))
        issue = next(i for i in issues if i.title == "Returning address of local variable")
        self.assertEqual(issue.severity, Severity.critical)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_returning_reference_to_local_variable(self):
        code = """
int& get_dangling_ref() {
    int local_val = 99;
    return local_val;
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Returning reference to local variable" for i in issues))
        issue = next(i for i in issues if i.title == "Returning reference to local variable")
        self.assertEqual(issue.severity, Severity.critical)
        self.assertEqual(issue.category, Category.correctness)

    def test_detects_unguarded_container_size_division(self):
        code = """
#include <vector>
int calc_avg(int sum, const std::vector<int>& items) {
    return sum / items.size();
}
"""
        issues = analyze_cpp(code)
        self.assertTrue(any(i.title == "Potential division by empty container size" for i in issues))

    def test_custom_size_method_is_not_treated_as_container_for_division(self):
        code = """
struct Gauge {
    int size() const { return 7; }
};

int calculate(Gauge gauge) {
    return 42 / gauge.size();
}
"""
        issues = analyze_cpp(code)
        self.assertFalse(
            any(i.title == "Potential division by empty container size" for i in issues)
        )


class CppQualityScoreScenariosTests(unittest.TestCase):
    """Quality score behavior when AI review is available, unavailable, or failed."""

    def test_buggy_code_receives_reduced_score_when_ai_is_unavailable(self):
        code = """
#include <iostream>

void f() {
    int arr[5];
    arr[5] = 10;
    int* p = nullptr;
    *p = 20;
}
"""
        analysis = analyze_code("cpp", code)
        self.assertGreaterEqual(len(analysis["issues"]), 2)

        result = calculate_quality_score(
            code=code,
            language="cpp",
            ai_issues=[],
            static_issues=analysis["issues"],
            ai_review_validated=False,
        )

        # 100 - 12 (error) - 20 (critical) = 68
        self.assertEqual(result["score"], 68)
        self.assertEqual(result["categories"]["correctness"], 68)
        self.assertEqual(result["categories"]["security"], 100)
        self.assertIn("Array index out of bounds: -12 points", " ".join(result["factors"]))
        self.assertIn("Null pointer dereference: -20 points", " ".join(result["factors"]))

    def test_clean_code_receives_100_when_ai_is_unavailable(self):
        code = """
#include <iostream>

int main() {
    std::cout << "Clean code" << std::endl;
    return 0;
}
"""
        analysis = analyze_code("cpp", code)
        self.assertEqual(analysis["issues"], [])

        result = calculate_quality_score(
            code=code,
            language="cpp",
            ai_issues=[],
            static_issues=analysis["issues"],
            ai_review_validated=False,
        )

        self.assertEqual(result["score"], 100)
        for cat, score in result["categories"].items():
            self.assertEqual(score, 100, f"Category {cat} should be 100")

    def test_duplicate_static_and_ai_findings_are_penalized_only_once(self):
        code = """
void f() {
    int arr[5];
    arr[5] = 10;
}
"""
        static_issue = {
            "title": "Array index out of bounds",
            "line": 4,
            "severity": "error",
            "category": "correctness",
            "source": "tree_sitter",
        }
        ai_issue = {
            "title": "Array index out of bounds",
            "line": 4,
            "severity": "error",
            "category": "correctness",
            "source": "ai",
            "confidence": "high",
        }
        result = calculate_quality_score(
            code=code,
            language="cpp",
            ai_issues=[ai_issue],
            static_issues=[static_issue],
            ai_review_validated=True,
        )
        # Only penalized once (12 points for error), not 24
        self.assertEqual(result["score"], 88)
        self.assertEqual(result["categories"]["correctness"], 88)

    def test_rejected_or_unvalidated_ai_findings_do_not_penalize_score(self):
        code = "int x = 1;\n"
        unvalidated_ai_issue = {
            "title": "Spurious AI finding",
            "line": 1,
            "severity": "critical",
            "category": "security",
            "source": "ai",
            "confidence": "high",
        }
        result = calculate_quality_score(
            code=code,
            language="cpp",
            ai_issues=[unvalidated_ai_issue],
            static_issues=[],
            ai_review_validated=False,
        )
        # ai_review_validated=False means unvalidated AI issues cannot penalize
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["categories"]["security"], 100)

    def test_category_scores_accurately_reflect_finding_categories(self):
        code = """
void f() {
    int arr[5];
    arr[5] = 10;
}
"""
        static_issue = {
            "title": "Array index out of bounds",
            "line": 4,
            "severity": "error",
            "category": "correctness",
            "source": "tree_sitter",
        }
        result = calculate_quality_score(
            code=code,
            language="cpp",
            ai_issues=[],
            static_issues=[static_issue],
            ai_review_validated=False,
        )
        self.assertEqual(result["categories"]["correctness"], 88)
        self.assertEqual(result["categories"]["security"], 100)
        self.assertEqual(result["categories"]["maintainability"], 100)
        self.assertEqual(result["categories"]["style"], 100)


class CppAIGroundingAndFailureScenariosTests(unittest.TestCase):
    """Grounding validation and AI failure scenarios for C++."""

    def test_cpp_keywords_and_literals_do_not_fail_grounding(self):
        code = """
#include <iostream>
int main() {
    int* ptr = nullptr;
    std::cout << *ptr << std::endl;
    return 0;
}
"""
        from app.analyzers.language_analyzer import (
            source_identifiers,
            source_identifiers_by_line,
        )
        ids = source_identifiers("cpp", code)
        line_ids = source_identifiers_by_line("cpp", code)
        self.assertIsNotNone(ids)
        self.assertIsNotNone(line_ids)

        # AI issue mentioning nullptr, delete, or pointer concepts
        issue = {
            "line": 4,
            "title": "Null pointer dereference of `ptr`",
            "explanation": "Dereferencing `ptr` which was initialized to `nullptr` causes undefined behavior.",
        }
        self.assertTrue(_issue_references_source(issue, code, ids, line_ids[4]))

    def test_hallucinated_variable_is_still_rejected_as_ungrounded(self):
        code = """
int main() {
    int actual_var = 1;
    return 0;
}
"""
        from app.analyzers.language_analyzer import (
            source_identifiers,
            source_identifiers_by_line,
        )
        ids = source_identifiers("cpp", code)
        line_ids = source_identifiers_by_line("cpp", code)

        fake_issue = {
            "line": 2,
            "title": "Error in `phantom_symbol`",
            "explanation": "Variable `ghost_data` is used improperly.",
        }
        self.assertFalse(_issue_references_source(
            fake_issue,
            code,
            ids,
            line_ids[fake_issue["line"]],
        ))

    def test_ai_fallback_preserves_static_cpp_findings(self):
        code = """
void f() {
    int arr[3];
    arr[3] = 1;
}
"""
        static_analysis = analyze_code("cpp", code)
        self.assertGreaterEqual(len(static_analysis["issues"]), 1)

        # Mock client returning an invalid response
        client = Mock()
        client.chat.completions.create.side_effect = Exception("API error")

        with patch("app.services.ai_reviewer._get_client", return_value=client):
            result = run_ai_review(
                code=code,
                language="cpp",
                project_name="cpp-project",
                static_issues=static_analysis["issues"],
            )

        self.assertFalse(result["ai_available"])
        self.assertEqual(result["failure_category"], "unexpected_error")
        self.assertEqual(len(result["static_issues"]), len(static_analysis["issues"]))
        self.assertIn("AI review unavailable", result["summary"])
        self.assertIn("Showing", result["summary"])


if __name__ == "__main__":
    unittest.main()
