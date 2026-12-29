# GlassPipe — The Flight Recorder for AI Agents

**See what your AI agent actually did. Share the trace in one click.**

[![PyPI](https://img.shields.io/pypi/v/glasspipe)](https://pypi.org/project/glasspipe/)
[![Python](https://img.shields.io/pypi/pyversions/glasspipe)](https://pypi.org/project/glasspipe/)
[![Tests](https://github.com/glasspipe/glasspipe/actions/workflows/tests.yml/badge.svg)](https://github.com/glasspipe/glasspipe/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-00c2ff)](https://github.com/glasspipe/glasspipe/blob/main/LICENSE)

![The GlassPipe dashboard, showing the steps of one run](https://raw.githubusercontent.com/glasspipe/glasspipe/main/docs/dashboard.png)

---

GlassPipe records what your AI agent does: every AI call, tool and step, with the time and cost of each. You look at it in a dashboard on your own computer, and you can share a run with a link.

> This page describes the next version, which is nearly ready. `pip install glasspipe` still gives you 0.2.0, without async, streaming and the new dashboard. [What's changing](https://github.com/glasspipe/glasspipe/blob/main/CHANGELOG.md)

---

## Your first ten minutes

### 1. Install it

You need Python 3.10 or newer. `python3 --version` shows yours. Install into a virtual environment, because many computers refuse to install Python packages without one:

```bash
python3 -m venv .venv
source .venv/bin/activate      # on Windows: .venv\Scripts\activate
pip install glasspipe
```

If you already have a virtual environment for your project, activate that one and run only the last line. No account, no API key, nothing to set up.

### 2. Look around with sample runs

```bash
glasspipe demo
glasspipe dashboard
```

The first command adds four made-up runs. The second opens the dashboard at `http://localhost:3000`. It keeps going until you press Ctrl+C, so use a second terminal for everything else, and run `source .venv/bin/activate` there too. If port 3000 is already in use, run `glasspipe dashboard --port 3001`.

Click a run, then click any step to see what went in and what came out.

### 3. Record your own run

Save this as `first_trace.py`:

```python
from glasspipe import trace, span

@trace
def my_first_agent(topic):
    with span("plan") as s:
        plan = f"I will research: {topic}"
        s.record(input={"topic": topic}, output={"plan": plan})

    with span("web_search", kind="tool") as s:
        results = ["Result 1", "Result 2"]
        s.record(input={"query": topic}, output={"results": results})

    return results

print(my_first_agent("AI agents"))
```

```bash
python first_trace.py
```

The run shows up in the dashboard by itself. `@trace` records one call of your function as a run. Each `span()` inside it is one step. Set `kind="tool"` for tools; leave it out for everything else.

---

## Use it on a real agent

Put `@trace` above the function that starts your agent. Calls to OpenAI (`chat.completions` and `responses`) and Anthropic (`messages`) inside it are recorded for you. This example needs `pip install openai` and an `OPENAI_API_KEY`:

```python
import openai
from glasspipe import trace

@trace
def my_agent(question):
    response = openai.chat.completions.create(
        model="gpt-6-luna",
        messages=[{"role": "user", "content": question}],
    )
    return response.choices[0].message.content

print(my_agent("Why is the sky blue?"))
```

For each AI call you see:

- the messages you sent and the answer, including streamed answers
- which tools the model asked for, and what it passed to them
- the model, tokens, time and cost. The cost is an estimate from public prices, and shows as unknown when GlassPipe doesn't know the price

It also works on `async` functions and on functions that use `yield`. When you stream from OpenAI's `chat.completions`, GlassPipe also asks OpenAI for the token counts, because they aren't sent otherwise. Your program doesn't see the difference.

---

## What the dashboard shows

- **Steps:** what ran, in what order, how long each step took, and which one failed or was slowest
- **Cost:** tokens and cost for each AI call and for the whole run
- **Compare:** put two runs side by side and see which steps were added, removed or changed speed
- **Versions:** mark runs with `@trace(version="v1.3.0")` and filter by version
- **Warnings while a run is going:** a tool that seems stuck in a loop, a high cost, far more steps than usual, or a run that takes over 5 minutes
- **Replay:** watch a run happen again in a few seconds

---

## Sharing a run

Open a run and click **Share**. You first see exactly what will be sent. Common secrets, such as API keys, passwords, emails and card numbers, are already hidden. No tool catches everything, so read it yourself, then click **Create public link**.

You get a link like [glasspipe.dev/t/7sq3QX](https://glasspipe.dev/t/7sq3QX). Anyone who has the link can open it, without an account. It works for 30 days.

To be able to remove it sooner, open **Delete token** and save the command before you close the window. It is shown only once:

```bash
curl -X DELETE "https://glasspipe.dev/v1/trace/<id>?token=<delete-token>"
```

Nothing leaves your computer until you click **Create public link**, and secrets are hidden before anything is sent.

---

## Examples

Two shared runs you can open right now:

- [Competitive Intel Agent](https://glasspipe.dev/t/7sq3QX), 8 steps
- [Support Agent](https://glasspipe.dev/t/TyvF6u), 4 steps

The [`examples`](https://github.com/glasspipe/glasspipe/tree/main/examples) folder isn't part of the package, so download the project first:

```bash
git clone https://github.com/glasspipe/glasspipe.git
cd glasspipe
python examples/hello.py                    # the smallest one: two steps
python examples/research_agent.py           # async: three pages read at the same time
python examples/streaming_agent.py          # an answer that arrives word by word
python examples/customer_support.py         # a model that asks for a tool
python examples/competitive_intel_agent.py  # 8 steps with tokens and cost
```

None of these need an API key. Two more show the same real OpenAI agent [without](https://github.com/glasspipe/glasspipe/blob/main/examples/live_customer_support_agent_before.py) and [with](https://github.com/glasspipe/glasspipe/blob/main/examples/live_customer_support_agent_traced.py) GlassPipe. They need `pip install openai` and an `OPENAI_API_KEY`, and each makes two paid calls that cost well under a cent.

---

## Settings

Your runs are saved in one file on your computer: `~/.glasspipe/traces.db`. Everything below is optional. Set it as an environment variable:

| Variable | What it does |
|---|---|
| `GLASSPIPE_DB_PATH` | Save runs in a different file. The folder must already exist. Use the same value for your agent and the dashboard |
| `GLASSPIPE_AGENT_VERSION` | The version for runs that don't set one in `@trace` |
| `GLASSPIPE_COST_ALERT_USD` | Warn when a run costs more than this while it is going (default 0.50) |
| `GLASSPIPE_REDACT_PATTERNS` | Hide more before sharing, as JSON: `{"order_id": "ORD-\\d+"}` |

---

## GlassPipe vs Langfuse vs LangSmith

Honest comparison. Pick the right tool for the job.

|                           | GlassPipe      | Langfuse         | LangSmith        |
| ------------------------- | -------------- | ---------------- | ---------------- |
| Install time              | ~60 seconds    | ~20 minutes      | ~20 minutes      |
| Account required          | Never          | Yes              | Yes              |
| Public trace links        | Yes, free      | On some plans    | Yes              |
| Runs on your computer     | Yes            | With Docker      | Self-hosted plan |
| Team workspaces           | No             | Yes              | Yes              |
| Production monitoring     | No             | Yes              | Yes              |
| Async support             | Yes            | Yes              | Yes              |
| Price                     | Free, OSS      | Free tier + paid | Free tier + paid |

---

## What v1 doesn't do

GlassPipe is small on purpose. It does **not**:

- Record LangChain by itself (only the OpenAI and Anthropic libraries)
- Support languages other than Python
- Provide team accounts, alerting, or production monitoring

If you need any of these today, use Langfuse, LangSmith, or Arize Phoenix. They're genuinely great tools.

---

## Built with

Python 3.10+ · Flask · HTMX · SQLite · SQLAlchemy  
Hosted share service: Vercel + Supabase Postgres

---

## License

MIT. Free forever. See [LICENSE](https://github.com/glasspipe/glasspipe/blob/main/LICENSE).

---

## Contributing

Issues and PRs welcome. This is v1 — there's plenty to improve.

- [See what changed](https://github.com/glasspipe/glasspipe/blob/main/CHANGELOG.md)
- [Open an issue](https://github.com/glasspipe/glasspipe/issues)

---

Built by [Yonatan Michelson](https://www.linkedin.com/in/yonatan-michelson) · [glasspipe.dev](https://glasspipe.dev)
