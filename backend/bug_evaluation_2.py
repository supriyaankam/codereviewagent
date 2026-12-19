from dotenv import load_dotenv
load_dotenv(".env")

from app.services.ai_reviewer import run_ai_review

code = """def calculate_total(price, quantity):
    discount = 10
    total = price * quantity
    return totl

print(calculate_total(100, 2))"""

result = run_ai_review(
    code,
    "python",
    "Bug Detection Evaluation 2",
    []
)

print("AI Available:", result.get("ai_available"))
print("Findings:", len(result.get("issues", [])))

for issue in result.get("issues", []):
    print("Title:", issue.get("title"))
    print("Category:", issue.get("category"))
    print("Line:", issue.get("line"))
    print("Severity:", issue.get("severity"))
    print("Confidence:", issue.get("confidence"))
    print("-" * 40)
