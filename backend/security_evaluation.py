from dotenv import load_dotenv
load_dotenv(".env")

from app.services.ai_reviewer import run_ai_review

code = """def calculate(user_input):
    return eval(user_input)

print(calculate(input("Enter expression: ")))"""

result = run_ai_review(
    code,
    "python",
    "Security Evaluation Test",
    []
)

print("AI Available:", result.get("ai_available"))
print("Findings:", len(result.get("issues", [])))

for issue in result.get("issues", []):
    print(issue)
