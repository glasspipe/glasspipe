"""The files in examples/ are the first code a new user runs, so run them here."""
import json
import os
import re
import sqlite3
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
SDK = Path(__file__).resolve().parents[1] / "src"


def run(name, tmp_path, **extra_env):
    """Run one example as a user would. Returns what it printed and its steps."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "GLASSPIPE_"))}
    db = tmp_path / "traces.db"
    env.update(GLASSPIPE_DB_PATH=str(db), PYTHONPATH=str(SDK), PYTHONIOENCODING="utf-8", **extra_env)
    done = subprocess.run([sys.executable, EXAMPLES / name], env=env, capture_output=True, text=True, timeout=60)
    steps = []
    if db.exists():
        with sqlite3.connect(db) as conn:
            steps = conn.execute(
                "select name, kind, status, output_json, metadata_json from spans order by started_at"
            ).fetchall()
    return done, steps


@pytest.mark.parametrize("name, steps", [
    ("hello.py", 2),
    ("research_agent.py", 5),
    ("streaming_agent.py", 2),
    ("customer_support.py", 4),
    ("competitive_intel_agent.py", 8),
])
def test_example_runs_without_a_key(name, steps, tmp_path):
    done, recorded = run(name, tmp_path)
    assert done.returncode == 0, done.stderr
    assert "warning" not in done.stderr
    assert len(recorded) == steps
    assert {step[2] for step in recorded} == {"ok"}


def test_live_pair_differs_only_in_glasspipe():
    def code(name):
        text = (EXAMPLES / f"live_customer_support_agent_{name}.py").read_text()
        return [line.strip() for line in text.split('"""', 2)[2].splitlines() if line.strip()]

    added = [line for line in code("traced") if line not in code("before")]
    assert added == [
        "from glasspipe import trace, span",
        'with span("look_up_account", kind="tool") as s:',
        's.record(input={"customer_id": customer_id}, output=account)',
        "@trace",
    ]
    assert [line for line in code("traced") if line not in added] == code("before")


class FakeOpenAI(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        base = {"id": "c", "created": 1, "model": body["model"]}
        if body.get("stream"):
            events = [{"choices": [{"index": 0, "delta": {"content": word}, "finish_reason": None}]}
                      for word in ("All ", "good.")]
            events.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
            kind = "text/event-stream"
            data = "".join(f"data: {json.dumps({**base, 'object': 'chat.completion.chunk', **e})}\n\n" for e in events)
            data += "data: [DONE]\n\n"
        else:
            kind = "application/json"
            request = {"id": "t1", "type": "function",
                       "function": {"name": "look_up_account", "arguments": '{"customer_id": "cus_1042"}'}}
            data = json.dumps({
                **base, "object": "chat.completion",
                "choices": [{"index": 0, "finish_reason": "tool_calls",
                             "message": {"role": "assistant", "content": None, "tool_calls": [request]}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
            })
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data.encode())

    def log_message(self, *args):
        pass


@pytest.mark.parametrize("name", ["before", "traced"])
def test_live_example_against_a_pretend_openai(name, tmp_path):
    pytest.importorskip("openai")
    server = HTTPServer(("127.0.0.1", 0), FakeOpenAI)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        done, steps = run(
            f"live_customer_support_agent_{name}.py", tmp_path, OPENAI_API_KEY="pretend",
            OPENAI_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1", NO_PROXY="127.0.0.1",
        )
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    assert "All good." in done.stdout
    if name == "before":
        assert steps == []
        return
    assert [step[0] for step in steps] == ["openai.chat.completions", "look_up_account", "openai.chat.completions"]
    assert json.loads(steps[0][3])["tool_calls"][0]["name"] == "look_up_account"
    assert json.loads(steps[2][3])["text"] == "All good."


def test_live_example_without_a_key_says_what_to_do(tmp_path):
    pytest.importorskip("openai")
    done, _ = run("live_customer_support_agent_traced.py", tmp_path)
    assert done.returncode == 1
    assert "OPENAI_API_KEY" in done.stderr
    assert "Traceback" not in done.stderr


def test_examples_use_models_with_a_known_price():
    from glasspipe.pricing import cost_usd

    for path in EXAMPLES.glob("*.py"):
        for model in re.findall(r'"model": "([^"]+)"', path.read_text()):
            assert cost_usd(model, 1, 1) is not None, (path.name, model)
