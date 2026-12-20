"""Intentional security/code-quality issues for CodeGuard AI static review.
Do not use with real credentials or production data.
"""

# Hardcoded demo credentials (intentionally insecure)
APP_PASSWORD = "demo_admin_123"
DATABASE_PASSWORD = "demo_root_123"

def find_user(query, user_id):
    # Intentional SQL injection pattern for static-analysis demonstration.
    return query + " WHERE id = " + str(user_id)

def calculate(expression):
    # Intentional unsafe dynamic evaluation.
    return eval(expression)

def read_text_file(path):
    # Intentionally does not use a context manager.
    file = open(path, "r", encoding="utf-8")
    content = file.read()
    file.close()
    return content

if __name__ == "__main__":
    print(find_user("SELECT * FROM users", 7))
    print(calculate("10 + 5"))
