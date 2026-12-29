"""@trace decorator and span() context manager."""
import asyncio
import functools
import inspect
import os
import sys
import threading
from contextvars import ContextVar
from typing import Any

from nanoid import generate as nanoid_generate

from glasspipe import storage

_current_run_id: ContextVar[str | None] = ContextVar("glasspipe_run_id", default=None)
_current_span_id: ContextVar[str | None] = ContextVar("glasspipe_span_id", default=None)

# Runs still in progress in this process. A thread or task can outlive the run
# it was started from; a @trace function called there then starts a new run.
_active_runs: set[str] = set()

# Called with the run id just before a run is saved as finished.
_on_run_end: list = []

_patched = False
_announced = False


def _new_id() -> str:
    return nanoid_generate(size=12)


class _Writes(threading.local):
    def __init__(self) -> None:
        self.busy = False
        self.waiting: list = []


_writes = _Writes()


def _safe_write(fn, *args, **kwargs) -> None:
    """Run a storage function. A storage problem never reaches the user's code.

    Python can clean up an abandoned stream at any moment, even halfway through
    another write on this thread. That write then waits for its turn, because
    starting it straight away would lock the database against itself.
    """
    _writes.waiting.append((fn, args, kwargs))
    if _writes.busy:
        return
    _writes.busy = True
    try:
        while _writes.waiting:
            fn, args, kwargs = _writes.waiting.pop(0)
            try:
                fn(*args, **kwargs)
            except Exception as exc:
                print(f"glasspipe warning: storage error ({type(exc).__name__}: {exc})", file=sys.stderr)
    finally:
        _writes.busy = False


def _activate() -> None:
    """Start watching the AI clients and new threads, on the first traced call."""
    global _patched
    if _patched:
        return
    _patched = True
    try:
        from glasspipe._threads import patch_threads
        from glasspipe.instruments import patch_all

        patch_threads()
        patch_all()
    except Exception as exc:
        print(f"glasspipe warning: some calls may not be recorded ({type(exc).__name__}: {exc})", file=sys.stderr)


def _outcome(exc: BaseException | None) -> tuple[str, str | None]:
    """The (status, error message) to save for how a piece of work ended."""
    if exc is None or isinstance(exc, GeneratorExit):
        return "ok", None  # GeneratorExit: the caller had read enough
    if isinstance(exc, SystemExit):
        if exc.code in (None, 0):
            return "ok", None
        return "error", f"The program exited: {exc.code}"
    if isinstance(exc, KeyboardInterrupt):
        return "error", "Stopped with Ctrl+C (KeyboardInterrupt)"
    if isinstance(exc, asyncio.CancelledError):
        return "error", "Cancelled before it finished (CancelledError)"
    try:
        message = str(exc)
    except Exception:
        message = ""
    return "error", message or type(exc).__name__


def _is_users_code(filename: str) -> bool:
    return not (
        filename.startswith((_OWN_FOLDER, _PYTHON_FOLDER, "<"))
        or "site-packages" in filename or "dist-packages" in filename
    )


_OWN_FOLDER = os.path.dirname(os.path.abspath(__file__)) + os.sep
_PYTHON_FOLDER = os.path.dirname(os.path.abspath(os.__file__)) + os.sep


def _error_details(exc: BaseException | None) -> dict | None:
    """What kind of error it was, and the last line of the user's own code it
    passed through. Only the file's name is kept, not the folders it is in."""
    if _outcome(exc)[0] == "ok":
        return None
    details = {"error_type": type(exc).__name__}
    try:
        tb = exc.__traceback__
        while tb is not None:
            code = tb.tb_frame.f_code
            if _is_users_code(code.co_filename):
                details["error_at"] = f"{os.path.basename(code.co_filename)}:{tb.tb_lineno} in {code.co_name}"
            tb = tb.tb_next
    except Exception:
        pass
    return details


# ---------------------------------------------------------------------------
# @trace decorator
# ---------------------------------------------------------------------------

def trace(fn=None, *, name: str | None = None, version: str | None = None):
    """Decorator that records a function call as a run in the trace DB.

    Supports both ``@trace`` and ``@trace(name="custom")`` call styles.
    Accepts an optional ``version`` kwarg to tag the run with an agent version.
    """
    if fn is None:
        # Called as @trace(name=...) — return the real decorator
        def decorator(func):
            return _make_wrapper(func, name or func.__name__, version=version)
        return decorator

    # Called as @trace (no parentheses)
    return _make_wrapper(fn, name or fn.__name__, version=version)


_OK = ("ok", None, None)


class _Recording:
    """One call of a traced function: a run, or a step if a run is already going."""

    def __init__(self, name: str, version: str | None) -> None:
        _activate()
        run_id = _current_run_id.get()
        self._is_run = run_id is None or run_id not in _active_runs
        if self._is_run:
            run_id, self._span_id = _new_id(), None
            _active_runs.add(run_id)
            _safe_write(
                storage.write_run_start,
                run_id, name, version or os.environ.get("GLASSPIPE_AGENT_VERSION"),
            )
        else:
            self._span_id = _new_id()
            _safe_write(
                storage.write_span_start,
                self._span_id, run_id, _current_span_id.get(), "agent", name,
            )
        self._run_id = run_id
        self._inside = (run_id, self._span_id)
        self._outside: tuple = (None, None)

    def enter(self) -> None:
        """Switch to this recording just before the user's code runs."""
        self._outside = (_current_run_id.get(), _current_span_id.get())
        _current_run_id.set(self._inside[0])
        _current_span_id.set(self._inside[1])

    def leave(self) -> None:
        """Switch back as soon as the user's code hands over control."""
        self._inside = (_current_run_id.get(), _current_span_id.get())
        _current_run_id.set(self._outside[0])
        _current_span_id.set(self._outside[1])

    def finish(self, status: str, error_message: str | None, details: dict | None) -> None:
        if not self._is_run:
            _safe_write(storage.write_span_end, self._span_id, status, metadata=details, error_message=error_message)
            return
        for callback in _on_run_end:
            try:
                callback(self._run_id)
            except Exception as exc:
                print(f"glasspipe warning: {type(exc).__name__}: {exc}", file=sys.stderr)
        _safe_write(storage.write_run_end, self._run_id, status, error_message, details)
        _active_runs.discard(self._run_id)
        global _announced
        if not _announced and status == "ok":
            _announced = True
            print("glasspipe: trace recorded — run glasspipe dashboard to view", file=sys.stderr)


def _make_wrapper(fn, run_name: str, version: str | None = None):
    # Each kind of function gets a wrapper of the same kind, so that code which
    # checks (web frameworks do) still sees an async function or a generator.
    if inspect.isasyncgenfunction(fn):
        return _wrap_async_generator(fn, run_name, version)
    if inspect.iscoroutinefunction(fn):
        return _wrap_async(fn, run_name, version)
    if inspect.isgeneratorfunction(fn):
        return _wrap_generator(fn, run_name, version)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        recording = _Recording(run_name, version)
        outcome = _OK
        recording.enter()
        try:
            return fn(*args, **kwargs)
        except BaseException as exc:
            outcome = *_outcome(exc), _error_details(exc)
            raise
        finally:
            recording.leave()
            recording.finish(*outcome)

    return wrapper


def _wrap_async(fn, run_name, version):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        recording = _Recording(run_name, version)
        outcome = _OK
        recording.enter()
        try:
            return await fn(*args, **kwargs)
        except BaseException as exc:
            outcome = *_outcome(exc), _error_details(exc)
            raise
        finally:
            recording.leave()
            recording.finish(*outcome)

    return wrapper


# A generator pauses at every yield and gives control back to its caller, who is
# not part of the run. So the run is switched on only while the generator works.

def _wrap_generator(fn, run_name, version):
    def step(recording, resume, value):
        recording.enter()
        try:
            return resume(value)
        finally:
            recording.leave()

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        recording = _Recording(run_name, version)
        outcome = _OK
        try:
            generator = fn(*args, **kwargs)
            resume, value = generator.send, None
            while True:
                try:
                    item = step(recording, resume, value)
                except StopIteration as stop:
                    return stop.value
                try:
                    resume, value = generator.send, (yield item)
                except GeneratorExit:
                    step(recording, lambda _: generator.close(), None)
                    raise
                except BaseException as exc:
                    resume, value = generator.throw, exc
        except BaseException as exc:
            outcome = *_outcome(exc), _error_details(exc)
            raise
        finally:
            recording.finish(*outcome)

    return wrapper


def _wrap_async_generator(fn, run_name, version):
    async def step(recording, resume, value):
        recording.enter()
        try:
            return await resume(value)
        finally:
            recording.leave()

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        recording = _Recording(run_name, version)
        outcome = _OK
        try:
            generator = fn(*args, **kwargs)
            resume, value = generator.asend, None
            while True:
                try:
                    item = await step(recording, resume, value)
                except StopAsyncIteration:
                    return
                try:
                    resume, value = generator.asend, (yield item)
                except GeneratorExit:
                    await step(recording, lambda _: generator.aclose(), None)
                    raise
                except BaseException as exc:
                    resume, value = generator.athrow, exc
        except BaseException as exc:
            outcome = *_outcome(exc), _error_details(exc)
            raise
        finally:
            recording.finish(*outcome)

    return wrapper


# ---------------------------------------------------------------------------
# span() context manager
# ---------------------------------------------------------------------------

_NOT_GIVEN: Any = object()


class SpanContext:
    def __init__(self, name: str, kind: str) -> None:
        self._name = name
        self._kind = kind
        self._used = False
        self._clear()

    def _clear(self) -> None:
        self._span_id: str = _new_id()
        self._parent_span_id: str | None = None
        self._input: Any = None
        self._output: Any = None
        self._metadata: Any = None

    def record(self, input: Any = _NOT_GIVEN, output: Any = _NOT_GIVEN, metadata: Any = _NOT_GIVEN) -> None:
        """Save details about this step. Call it as often as you like: only what
        you pass is replaced, and metadata objects are combined."""
        if input is not _NOT_GIVEN:
            self._input = input
        if output is not _NOT_GIVEN:
            self._output = output
        if metadata is not _NOT_GIVEN:
            if isinstance(self._metadata, dict) and isinstance(metadata, dict):
                metadata = {**self._metadata, **metadata}
            self._metadata = metadata

    def __enter__(self) -> "SpanContext":
        run_id = _current_run_id.get()
        if run_id is None:
            raise RuntimeError("span() must be called inside a @trace-decorated function")
        if self._used:
            self._clear()  # the same object used again is a new step
        self._used = True
        self._parent_span_id = _current_span_id.get()
        _safe_write(
            storage.write_span_start,
            self._span_id, run_id, self._parent_span_id, self._kind, self._name,
        )
        _current_span_id.set(self._span_id)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        _current_span_id.set(self._parent_span_id)
        status, error_message = _outcome(exc_val)
        metadata, details = self._metadata, _error_details(exc_val)
        if details:
            if metadata is not None and not isinstance(metadata, dict):
                metadata = {"value": metadata}  # as storage would, to make room
            metadata = {**details, **(metadata or {})}
        _safe_write(
            storage.write_span_end,
            self._span_id,
            status,
            self._input,
            self._output,
            metadata,
            error_message,
        )
        return False  # never suppress exceptions

    async def __aenter__(self) -> "SpanContext":
        return self.__enter__()

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> bool:
        return self.__exit__(exc_type, exc_val, exc_tb)


def span(name: str, kind: str = "custom") -> SpanContext:
    return SpanContext(name, kind)
