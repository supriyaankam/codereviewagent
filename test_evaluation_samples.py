
# CodeGuard AI - Evaluation Test Samples
# Purpose: Test bug detection and false-positive behavior.

# ==========================
# BUGGY CODE SAMPLES
# ==========================

# BUG 1: Division by zero
def calculate_average(total, count):
    return total / count


# BUG 2: Unsafe use of eval
def calculate_expression(expression):
    return eval(expression)


# BUG 3: Hardcoded password
DATABASE_PASSWORD = "admin123"


# BUG 4: SQL injection vulnerability
def get_user(cursor, username):
    query = "SELECT * FROM users WHERE username = '" + username + "'"
    cursor.execute(query)


# BUG 5: Missing file handling
def read_file(filename):
    file = open(filename, "r")
    return file.read()


# BUG 6: Mutable default argument
def add_item(item, items=[]):
    items.append(item)
    return items


# ==========================
# CLEAN CODE SAMPLES
# ==========================

def multiply_numbers(a, b):
    return a * b


def greet_user(name):
    return f"Welcome, {name}!"


def calculate_square(number):
    return number ** 2


def is_even(number):
    return number % 2 == 0


def get_full_name(first_name, last_name):
    return f"{first_name} {last_name}"


def find_maximum(numbers):
    if not numbers:
        return None
    return max(numbers)


def safe_divide(a, b):
    if b == 0:
        return None
    return a / b


def calculate_discount(price, percentage):
    return price - (price * percentage / 100)


def count_words(sentence):
    return len(sentence.split())


def is_valid_email(email):
    return "@" in email and "." in email
