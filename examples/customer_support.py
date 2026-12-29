"""A support agent whose AI model asks for a tool. No API key needed.

The model's answers are made up here, but saved the way GlassPipe saves real
ones. Open the first step in the dashboard to see which tool the model asked
for and what it passed to it.

Run:
    python examples/customer_support.py
    glasspipe dashboard
"""
import time

from glasspipe import trace, span

ARTICLES = {"billing": "A second charge that says 'pending' disappears within 2 days."}


@trace
def customer_support_agent(question):
    with span("classify_intent", kind="llm") as s:
        time.sleep(0.15)  # stands in for a real AI call
        request = {"name": "fetch_kb_article", "arguments": {"topic": "billing"}}
        s.record(
            input=[{"role": "user", "content": question}],
            output={"text": None, "tool_calls": [request]},
            metadata={"model": "gpt-6-luna", "prompt_tokens": 310, "completion_tokens": 20},
        )

    with span(request["name"], kind="tool") as s:
        time.sleep(0.05)
        article = ARTICLES[request["arguments"]["topic"]]
        s.record(input=request["arguments"], output=article)

    with span("draft_response", kind="llm") as s:
        time.sleep(0.25)
        reply = f"Sorry about that! {article}"
        s.record(
            input=[{"role": "user", "content": question}, {"role": "tool", "content": article}],
            output={"text": reply},
            metadata={"model": "gpt-6-luna", "prompt_tokens": 420, "completion_tokens": 35},
        )

    with span("quality_check") as s:
        s.record(input=reply, output={"polite": True, "short_enough": len(reply) < 200})

    return reply


if __name__ == "__main__":
    print(customer_support_agent("Why was I charged twice this month?"))
