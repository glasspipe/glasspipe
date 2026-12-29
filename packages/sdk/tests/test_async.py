"""Async functions and generators must record as faithfully as plain ones."""
import asyncio
import inspect

import pytest

from glasspipe import span, trace


def test_an_async_function_is_timed_until_it_finishes(db):
    @trace(name="agent", version="v2")
    async def agent(x):
        with span("work"):
            await asyncio.sleep(0.05)
        return x * 2

    assert inspect.iscoroutinefunction(agent)
    assert asyncio.run(agent(4)) == 8
    run = db.run
    assert (run["status"], run["agent_version"]) == ("ok", "v2")
    assert run["ended_at"] >= db.span("work")["ended_at"] > db.span("work")["started_at"]


def test_async_errors_are_recorded_and_raised(db):
    @trace
    async def agent():
        await asyncio.sleep(0)
        raise ValueError("async boom")

    with pytest.raises(ValueError, match="async boom"):
        asyncio.run(agent())
    assert (db.run["status"], db.run["error_message"]) == ("error", "async boom")


def test_async_with_works_too(db):
    @trace
    async def agent():
        async with span("step") as s:
            s.record(output=1)

    asyncio.run(agent())
    assert db.span("step")["output"] == 1


def test_steps_running_at_the_same_time_keep_the_right_parent(db):
    @trace
    async def worker(n):
        with span(f"outer-{n}"):
            await asyncio.sleep(0.01 * (3 - n))
            with span(f"inner-{n}"):
                await asyncio.sleep(0.01)

    @trace
    async def agent():
        with span("group"):
            await asyncio.gather(*(worker(n) for n in range(3)))
        with span("after"):
            pass

    asyncio.run(agent())
    by_id = {s["id"]: s for s in db.spans}
    for n in range(3):
        inner, outer = db.span(f"inner-{n}"), db.span(f"outer-{n}")
        assert inner["parent_span_id"] == outer["id"]
        worker_step = by_id[outer["parent_span_id"]]
        assert worker_step["name"] == "worker"
        assert by_id[worker_step["parent_span_id"]]["name"] == "group"
    assert db.span("after")["parent_span_id"] is None
    assert len(db.runs) == 1


def test_separate_runs_at_the_same_time_stay_separate(db):
    @trace
    async def agent(n):
        with span(f"step-{n}"):
            await asyncio.sleep(0.01)

    async def main():
        await asyncio.gather(agent(1), agent(2))

    asyncio.run(main())
    assert len(db.runs) == 2
    assert db.span("step-1")["run_id"] != db.span("step-2")["run_id"]


def test_work_moved_to_a_thread_stays_in_the_run(db):
    def blocking():
        with span("blocking"):
            pass

    @trace
    async def agent():
        with span("parent"):
            await asyncio.to_thread(blocking)
            await asyncio.get_running_loop().run_in_executor(None, blocking)

    asyncio.run(agent())
    blocking_steps = [s for s in db.spans if s["name"] == "blocking"]
    assert [s["parent_span_id"] for s in blocking_steps] == [db.span("parent")["id"]] * 2


def test_a_cancelled_task_is_not_saved_as_ok(db):
    @trace
    async def agent():
        with span("slow"):
            await asyncio.sleep(10)

    async def main():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(agent(), 0.02)

    asyncio.run(main())
    assert db.run["status"] == db.span("slow")["status"] == "error"
    assert "ancelled" in db.run["error_message"]


def test_a_generator_is_recorded_until_it_is_used_up(db):
    @trace
    def agent():
        with span("first"):
            got = yield 1
        with span("second") as s:
            s.record(output=got)
            yield 2
        return "end"

    assert inspect.isgeneratorfunction(agent)

    def outside():
        with pytest.raises(RuntimeError):
            with span("outside"):  # the caller is not part of the run
                pass

    gen = agent()
    assert next(gen) == 1
    outside()
    assert gen.send("hello") == 2
    outside()
    with pytest.raises(StopIteration) as stop:
        next(gen)
    assert stop.value.value == "end"
    assert db.run["status"] == "ok"
    assert db.span("second")["output"] == "hello"
    assert db.span("second")["parent_span_id"] is None


def test_a_generator_handles_errors_thrown_into_it(db):
    @trace
    def agent():
        try:
            yield 1
        except KeyError:
            yield "handled"

    gen = agent()
    next(gen)
    assert gen.throw(KeyError("x")) == "handled"
    gen.close()
    assert db.run["status"] == "ok"


def test_an_async_generator_is_recorded_until_it_is_used_up(db):
    closed = []

    @trace
    async def agent():
        try:
            for n in range(3):
                with span(f"step-{n}"):
                    await asyncio.sleep(0)
                    yield n
        finally:
            closed.append(True)

    assert inspect.isasyncgenfunction(agent)

    async def main():
        assert [n async for n in agent()] == [0, 1, 2]
        stream = agent()
        assert await stream.__anext__() == 0
        await stream.aclose()

    asyncio.run(main())
    assert closed == [True, True]
    assert [r["status"] for r in db.runs] == ["ok", "ok"]
    assert [s["name"] for s in db.spans] == ["step-0", "step-1", "step-2", "step-0"]
    assert all(s["ended_at"] for s in db.spans)


def test_an_async_generator_that_fails(db):
    @trace
    async def agent():
        yield 1
        raise ValueError("halfway")

    async def main():
        with pytest.raises(ValueError, match="halfway"):
            async for _ in agent():
                pass

    asyncio.run(main())
    assert (db.run["status"], db.run["error_message"]) == ("error", "halfway")


def test_an_async_generator_read_from_different_tasks(db):
    @trace
    async def agent():
        with span("whole"):
            yield 1
            yield 2

    async def main():
        stream = agent()
        assert await asyncio.create_task(stream.__anext__()) == 1
        assert await asyncio.create_task(stream.__anext__()) == 2
        with pytest.raises(StopAsyncIteration):
            await asyncio.create_task(stream.__anext__())

    asyncio.run(main())
    assert db.run["status"] == db.span("whole")["status"] == "ok"
