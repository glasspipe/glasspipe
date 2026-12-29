"""A small support agent, WITH GlassPipe.

The model asks for the customer's account, the program looks it up, and the
model's reply is printed while it is being written. Compare this file with
live_customer_support_agent_before.py to see how little was added: an import,
@trace on the agent, and a span() around the tool. The AI calls record themselves.

This makes two real, paid calls to OpenAI (well under a cent in total).

Run:
    pip install glasspipe openai
    export OPENAI_API_KEY=your-key
    python examples/live_customer_support_agent_traced.py
    glasspipe dashboard
"""
import json
import os
import sys

from openai import OpenAI

from glasspipe import trace, span

# This model only accepts tools here when reasoning is off.
MODEL = {"model": "gpt-6-luna", "reasoning_effort": "none"}

TOOLS = [{
    "type": "function",
    "function": {
        "name": "look_up_account",
        "description": "Get a customer's plan and recent charges.",
        "parameters": {
            "type": "object",
            "properties": {"customer_id": {"type": "string"}},
            "required": ["customer_id"],
        },
    },
}]


def look_up_account(customer_id):
    with span("look_up_account", kind="tool") as s:
        account = {"customer_id": customer_id, "plan": "Pro", "charges": ["$49 paid", "$49 pending"]}
        s.record(input={"customer_id": customer_id}, output=account)
    return account


@trace
def customer_support_agent(message):
    client = OpenAI()
    messages = [
        {"role": "system", "content": "You are a support agent. Pending charges disappear within 2 days. Reply in under 80 words."},
        {"role": "user", "content": message},
    ]

    # 1. The model reads the message and asks for the account
    answer = client.chat.completions.create(
        **MODEL, messages=messages, tools=TOOLS, tool_choice="required",
    ).choices[0].message
    messages.append(answer.model_dump(exclude_none=True))

    # 2. The program looks it up
    for request in answer.tool_calls:
        account = look_up_account(**json.loads(request.function.arguments))
        messages.append({"role": "tool", "tool_call_id": request.id, "content": json.dumps(account)})

    # 3. The model writes the reply, piece by piece
    for chunk in client.chat.completions.create(**MODEL, messages=messages, stream=True):
        if chunk.choices:
            print(chunk.choices[0].delta.content or "", end="", flush=True)
    print()


if __name__ == "__main__":
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit("Set OPENAI_API_KEY first. This example makes real calls to OpenAI.")
    customer_support_agent("I'm customer cus_1042. I was charged twice yesterday. Can you fix this?")
