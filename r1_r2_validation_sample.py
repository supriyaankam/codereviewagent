"""
CodeGuard AI - Common R1 and R2 validation sample.
Intentional bugs and clean functions for testing.
"""

# TEST 1: Potential division by zero
def divide_numbers(a, b):
    return a / b


# TEST 2: Unsafe use of eval
def calculate_expression(expression):
    return eval(expression)


# TEST 3: Hardcoded test credential
API_KEY = "TEST_ONLY_FAKE_API_KEY_123456"


# TEST 4: Potential index out of range
def get_first_item(items):
    return items[0]


# TEST 5: Clean function
def add_numbers(a, b):
    return a + b


# TEST 6: Clean function
def get_user_message(name):
    return f"Welcome, {name}"
