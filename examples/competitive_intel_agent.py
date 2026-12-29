"""An agent with 8 steps, 7 of them AI calls. No API key needed.

The answers and token counts are made up. GlassPipe works out what each call
would cost: open the Cost tab in the dashboard to compare them.

Run:
    python examples/competitive_intel_agent.py
    glasspipe dashboard
"""
import time

from glasspipe import trace, span


def ask(step, question, answer, tokens_in, tokens_out):
    """Stands in for a real AI call."""
    with span(step, kind="llm") as s:
        time.sleep(tokens_out / 4000)
        s.record(
            input=[{"role": "user", "content": question}],
            output={"text": answer},
            metadata={"model": "gpt-6-sol", "prompt_tokens": tokens_in, "completion_tokens": tokens_out},
        )
    return answer


@trace
def competitive_intel_agent(company):
    with span("search_competitors", kind="tool") as s:
        time.sleep(0.15)
        found = {"Dynatrace": 580, "New Relic": 520, "Splunk": 490}
        s.record(input={"company": company}, output={"competitors": list(found)})

    ask("plan", f"How should I compare {company} with {', '.join(found)}?",
        "Look at each one on its own, then compare price, customers and features.", 85, 420)

    notes = [
        ask(f"analyze_{name.lower().replace(' ', '_')}", f"What should {company} know about {name}?",
            f"{name} sells to some of the same customers.", 120, tokens)
        for name, tokens in found.items()
    ]

    findings = ask("synthesize_findings", "What stands out?\n" + "\n".join(notes),
                   "All three compete for the same customers.", 350, 620)
    brief = ask("draft_brief", f"Write a short brief. {findings}",
                f"{company} has three close competitors. {findings}", 480, 780)
    ask("review", f"Check this brief: {brief}", "Clear and short. Good to send.", 650, 310)
    return brief


if __name__ == "__main__":
    print(competitive_intel_agent("Datadog"))
