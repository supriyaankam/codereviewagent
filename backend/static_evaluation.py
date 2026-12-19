from collections import Counter
from app.services.code_analyzer import analyze_code


test_cases = {
    "Security - eval": {
        "code": """def calculate(user_input):
    return eval(user_input)

print(calculate(input("Enter expression: ")))
""",
        "expected": ["eval"]
    },

    "Clean addition": {
        "code": '''"""Basic arithmetic module."""

def add(a, b):
    """Return the sum of two numbers."""
    return a + b

result = add(10, 20)
print(result)
''',
        "expected": []
    },

    "Undefined and unused variables": {
        "code": """def calculate_total(price, quantity):
    discount = 10
    total = price * quantity
    return totl

print(calculate_total(100, 2))
""",
        "expected": [
            "undefined-variable",
            "unused-discount",
            "unused-total"
        ]
    },

    "Hardcoded Password": {
        "code": '''"""Login configuration."""

PASSWORD = "DemoSecret123!"

def login():
    """Return the configured password."""
    return PASSWORD
''',
        "expected": ["hardcoded-password"]
    },

    "Division by zero - numeric literal": {
        "code": '''"""Division example."""

def divide():
    """Divide two numeric values."""
    return 10 / 0
''',
        "expected": ["division-by-zero"]
    },

    "Division by zero - typed parameter": {
        "code": '''"""Typed division example."""

def divide(value: int):
    """Divide an integer by zero."""
    return value / 0
''',
        "expected": ["division-by-zero"]
    },

    "Division by zero - unknown parameter": {
        "code": '''"""Unknown parameter division example."""

def divide(value):
    """Divide an unknown value by zero."""
    return value / 0
''',
        "expected": []
    },

    "Unused Import": {
        "code": '''"""Calculation module."""

import os

def calculate_total(price, quantity):
    """Return the total price."""
    return price * quantity
''',
        "expected": ["unused-import"]
    },

    "Clean Documented Function": {
        "code": '''"""Basic arithmetic operations."""

def calculate_total(price, quantity):
    """Return the total price for the given quantity."""
    total = price * quantity
    return total

print(calculate_total(100, 2))
''',
        "expected": []
    },

    "SQL Injection Pattern": {
        "code": '''"""Database query example."""

def get_user(cursor, username):
    """Retrieve a user by name."""
    query = "SELECT * FROM users WHERE name = '" + username + "'"
    cursor.execute(query)
    return cursor.fetchall()
''',
        "expected": ["sql-injection"]
    }
}


def classify(issue):
    title = issue.get("title", "").lower()
    description = issue.get("description", "").lower()
    text = title + " " + description

    if "eval" in text:
        return "eval"

    if "undefined-variable" in title:
        return "undefined-variable"

    if "unused-variable" in title:
        if "discount" in description:
            return "unused-discount"
        if "total" in description:
            return "unused-total"

    if "hardcoded password" in text or "hardcoded_password" in text:
        return "hardcoded-password"

    if any(term in text for term in [
        "division by zero",
        "divide by zero",
        "division or remainder by zero",
        "division or remainder by constant zero",
        "division_by_zero"
    ]):
        return "division-by-zero"

    if "unused-import" in title:
        return "unused-import"

    if "sql" in text and (
        "injection" in text or "hardcoded_sql" in text
    ):
        return "sql-injection"

    return None


tp = fp = fn = tn = 0
other_findings = 0

print("\\nCODEGUARD EXPANDED EVALUATION")
print("=" * 70)

for name, test in test_cases.items():
    result = analyze_code("python", test["code"])
    issues = result.get("issues", [])

    detected = [
        label
        for issue in issues
        if (label := classify(issue)) is not None
    ]

    expected = test["expected"]

    expected_counts = Counter(expected)
    detected_counts = Counter(detected)

    case_tp = sum((expected_counts & detected_counts).values())
    case_fn = sum((expected_counts - detected_counts).values())
    case_fp = sum((detected_counts - expected_counts).values())

    tp += case_tp
    fn += case_fn
    fp += case_fp

    if not expected and not detected:
        tn += 1

    other = len(issues) - len(detected)
    other_findings += other

    print(f"\\nTEST: {name}")
    print("Expected:", expected)
    print("Detected:", detected)
    print(f"TP: {case_tp} | FP: {case_fp} | FN: {case_fn}")
    print("Unclassified / other findings:", other)

    for issue in issues:
        print(
            " -", issue.get("title"),
            "| Line:", issue.get("line"),
            "| Source:", issue.get("source")
        )

precision = tp / (tp + fp) if tp + fp else 0
recall = tp / (tp + fn) if tp + fn else 0
f1 = (
    2 * precision * recall / (precision + recall)
    if precision + recall else 0
)

print("\\n" + "=" * 70)
print("FINAL METRICS")
print("=" * 70)
print("Total test cases:", len(test_cases))
print("TP:", tp)
print("FP:", fp)
print("FN:", fn)
print("Clean True-Negative Samples:", tn)
print("Unclassified / Other Findings:", other_findings)
print("Precision:", round(precision * 100, 2), "%")
print("Recall:", round(recall * 100, 2), "%")
print("F1 Score:", round(f1 * 100, 2), "%")
