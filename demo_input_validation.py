"""Intentional input-validation and error-handling issues."""

def register_user(username, age, email):
    # Missing validation for empty username and malformed email.
    # Type/range validation for age is also missing.
    if age < 18:
        return "Registration rejected"
    return "Registered: " + username + " (" + email + ")"

def get_discount(price, percentage):
    # Missing range checks: percentage can be negative or above 100.
    return price - (price * percentage / 100)

def parse_quantity(value):
    # Invalid input raises ValueError instead of returning a controlled result.
    return int(value)

if __name__ == "__main__":
    print(register_user("", -2, "not-an-email"))
    print(get_discount(100, 150))
    print(parse_quantity("many"))
