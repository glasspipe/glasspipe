"""The smallest example: one agent with two steps. No API key needed.

Run:
    python examples/hello.py
    glasspipe dashboard
"""
from glasspipe import trace, span


@trace
def hello_agent(question):
    with span("plan") as s:
        plan = f"I will answer: {question}"
        s.record(input=question, output=plan)

    with span("respond") as s:
        answer = "42"
        s.record(input=plan, output=answer)

    return answer


if __name__ == "__main__":
    print(hello_agent("What is the meaning of life?"))
