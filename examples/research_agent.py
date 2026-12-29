"""An async agent that reads three pages at the same time. No API key needed.

In the dashboard, the three fetch_page steps overlap: they ran side by side.

Run:
    python examples/research_agent.py
    glasspipe dashboard
"""
import asyncio

from glasspipe import trace, span


async def fetch_page(url, seconds):
    async with span("fetch_page", kind="tool") as s:
        await asyncio.sleep(seconds)  # stands in for a real download
        text = f"What {url} says about the topic."
        s.record(input={"url": url}, output={"text": text})
        return text


@trace
async def async_research_agent(topic):
    with span("plan") as s:
        urls = ["example.com/guide", "example.com/news", "example.com/paper"]
        s.record(input={"topic": topic}, output={"urls": urls})

    pages = await asyncio.gather(
        fetch_page(urls[0], 0.2),
        fetch_page(urls[1], 0.4),
        fetch_page(urls[2], 0.3),
    )

    with span("summarize") as s:
        summary = f"Read {len(pages)} pages about {topic}."
        s.record(input={"pages": pages}, output={"summary": summary})

    return summary


if __name__ == "__main__":
    print(asyncio.run(async_research_agent("AI agents")))
