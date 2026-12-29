"""Runs and steps must be recorded as they really happened."""
import datetime
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from glasspipe import span, trace


# --- how a run ended -------------------------------------------------------

@pytest.mark.parametrize("stop", [KeyboardInterrupt(), SystemExit(1), SystemExit("no config")])
def test_a_stopped_program_is_not_saved_as_ok(db, stop):
    @trace
    def inner():
        raise stop

    @trace
    def agent():
        inner()

    with pytest.raises(type(stop)):
        agent()

    assert db.run["status"] == "error"
    assert db.run["error_message"]
    assert db.run["ended_at"]
    assert db.span("inner")["status"] == "error"


def test_a_clean_exit_is_not_an_error(db):
    @trace
    def agent():
        with span("work"):
            sys.exit(0)

    with pytest.raises(SystemExit):
        agent()
    assert db.run["status"] == "ok"
    assert db.span("work")["status"] == "ok"


def test_an_error_without_a_message_still_says_what_it_was(db):
    @trace
    def agent():
        with span("work"):
            raise TimeoutError()

    with pytest.raises(TimeoutError):
        agent()
    assert db.run["error_message"] == "TimeoutError"
    assert db.span("work")["error_message"] == "TimeoutError"


def test_an_error_whose_message_cannot_be_read_is_still_raised_as_itself(db):
    class Awkward(Exception):
        def __str__(self):
            raise ValueError("no message for you")

    @trace
    def agent():
        with span("work"):
            raise Awkward()

    with pytest.raises(Awkward):
        agent()
    assert db.run["error_message"] == "Awkward"


# --- record() --------------------------------------------------------------

def test_recording_input_then_output_keeps_both(db):
    @trace
    def agent():
        with span("search") as s:
            s.record(input={"q": "hello"})
            s.record(metadata={"source": "web"})
            s.record(output=["a"], metadata={"tries": 2})

    agent()
    step = db.span("search")
    assert step["input"] == {"q": "hello"}
    assert step["output"] == ["a"]
    assert step["metadata"] == {"source": "web", "tries": 2}


@pytest.mark.parametrize("given, stored", [
    ("from cache", {"value": "from cache"}),
    (["a", "b"], {"value": ["a", "b"]}),
    (5, {"value": 5}),
    ({"when": datetime.date(2026, 1, 2)}, {"when": "datetime.date(2026, 1, 2)"}),
    ({("a", 1): "x"}, {"value": "{('a', 1): 'x'}"}),
])
def test_metadata_is_always_stored_as_an_object(db, given, stored):
    @trace
    def agent():
        with span("step") as s:
            s.record(metadata=given)

    agent()
    assert db.span("step")["metadata"] == stored


def test_run_page_opens_when_metadata_was_plain_text(db):
    from glasspipe._dashboard import app

    @trace
    def agent():
        with span("step", kind="llm") as s:
            s.record(metadata="from cache")

    agent()
    app.config["TESTING"] = True
    with app.test_client() as client:
        assert client.get(f"/run/{db.run['id']}").status_code == 200


def test_one_unusual_value_does_not_flatten_the_rest(db):
    class Message:
        def model_dump(self, **_):
            return {"role": "assistant", "content": "hi"}

    class Broken:
        def __repr__(self):
            raise RuntimeError("cannot be shown")

    @trace
    def agent():
        with span("step") as s:
            s.record(input=[{"role": "user"}, Message()], output={"ok": 1, "bad": Broken()})

    agent()
    step = db.span("step")
    assert step["input"] == [{"role": "user"}, {"role": "assistant", "content": "hi"}]
    assert step["output"]["ok"] == 1
    assert "Broken" in step["output"]["bad"]


def test_the_same_span_object_can_be_used_twice(db):
    @trace
    def agent():
        step = span("again")
        for n in range(2):
            with step:
                step.record(output=n)

    agent()
    assert [s["output"] for s in db.spans] == [0, 1]


# --- threads ---------------------------------------------------------------

def _step(name):
    with span(name):
        pass


def test_a_thread_started_in_a_run_belongs_to_that_run(db):
    @trace
    def agent():
        with span("parent"):
            t = threading.Thread(target=_step, args=("child",))
            t.start()
            t.join()

    agent()
    assert db.span("child")["parent_span_id"] == db.span("parent")["id"]


def test_thread_subclasses_work_too(db):
    done = []

    class Worker(threading.Thread):
        def run(self):
            _step("child")
            done.append(True)

    @trace
    def agent():
        w = Worker()
        w.start()
        w.join()
        assert "run" not in vars(w)

    agent()
    assert done and db.span("child")["run_id"] == db.run["id"]


def test_a_shared_thread_pool_never_mixes_up_runs(db):
    with ThreadPoolExecutor(max_workers=1) as pool:
        @trace
        def agent(name):
            with span(f"parent-{name}"):
                pool.submit(_step, f"child-{name}").result()

        agent("a")
        agent("b")
        for name in "ab":
            child, parent = db.span(f"child-{name}"), db.span(f"parent-{name}")
            assert child["parent_span_id"] == parent["id"]
            assert child["run_id"] == parent["run_id"]

        # Work sent from outside any run stays outside.
        with pytest.raises(RuntimeError, match="must be called inside"):
            pool.submit(_step, "orphan").result()


def test_a_thread_that_outlives_its_run_starts_new_runs(db):
    run_over = threading.Event()

    @trace
    def later():
        pass

    def background():
        run_over.wait(5)
        later()

    @trace
    def agent():
        t = threading.Thread(target=background)
        t.start()
        return t

    t = agent()
    run_over.set()
    t.join()
    assert [r["name"] for r in db.runs] == ["agent", "later"]


def test_starting_a_thread_twice_still_raises_the_usual_error(db):
    @trace
    def agent():
        t = threading.Thread(target=lambda: None)
        t.start()
        t.join()
        with pytest.raises(RuntimeError):
            t.start()

    agent()
    assert db.run["status"] == "ok"
