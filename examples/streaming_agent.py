"""An agent that hands over its answer word by word. No API key needed.

@trace works on functions that use `yield`. The run ends after the last word,
so its time covers the whole answer.

Run:
    python examples/streaming_agent.py
    glasspipe dashboard
"""
import time

from glasspipe import trace, span


@trace
def streaming_agent(question):
    with span("look_up_facts", kind="tool") as s:
        time.sleep(0.1)
        s.record(input={"question": question}, output={"facts": ["Flight recorders are bright orange."]})

    with span("write_answer") as s:
        words = []
        for word in "They are orange so people can find them after a crash.".split():
            time.sleep(0.05)
            words.append(word)
            yield word + " "
        s.record(input={"question": question}, output={"text": " ".join(words)})

    yield "\n"


if __name__ == "__main__":
    for piece in streaming_agent("Why are flight recorders orange?"):
        print(piece, end="", flush=True)
