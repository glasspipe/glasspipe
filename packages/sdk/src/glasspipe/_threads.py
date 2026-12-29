"""Lets threads started inside a run record to that run.

Python does not pass the current run on to new threads, so without this a
span() in a thread fails. Nothing changes for threads started outside a run.
"""
import functools
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import thread as _pool_module

from glasspipe.trace import _active_runs, _current_run_id, _current_span_id

_POOL_WORKER = getattr(_pool_module, "_worker", None)


def _in_current_run(fn):
    """Return fn, set up to run as part of the run that is current right now."""
    run_id, span_id = _current_run_id.get(), _current_span_id.get()

    @functools.wraps(fn, updated=())
    def runner(*args, **kwargs):
        before = _current_run_id.get(), _current_span_id.get()
        _current_run_id.set(run_id)
        _current_span_id.set(span_id)
        try:
            return fn(*args, **kwargs)
        finally:
            _current_run_id.set(before[0])
            _current_span_id.set(before[1])

    return runner


def _traced_start(original):
    @functools.wraps(original)
    def start(self, *args, **kwargs):
        # A pool's worker threads serve many runs. submit() below tells each job
        # which run it belongs to, so the thread itself must not keep one.
        is_pool_worker = _POOL_WORKER is not None and getattr(self, "_target", None) is _POOL_WORKER
        if _current_run_id.get() not in _active_runs or is_pool_worker or "run" in vars(self):
            return original(self, *args, **kwargs)

        run = _in_current_run(self.run)

        def run_once():
            vars(self).pop("run", None)  # leave the thread object as we found it
            run()

        self.run = run_once
        try:
            return original(self, *args, **kwargs)
        except BaseException:
            vars(self).pop("run", None)
            raise

    return start


def _traced_submit(original):
    @functools.wraps(original)
    def submit(self, fn, /, *args, **kwargs):
        if _current_run_id.get() in _active_runs:
            fn = _in_current_run(fn)
        return original(self, fn, *args, **kwargs)

    return submit


_done = False


def patch_threads() -> None:
    global _done
    if _done:
        return
    _done = True
    threading.Thread.start = _traced_start(threading.Thread.start)
    ThreadPoolExecutor.submit = _traced_submit(ThreadPoolExecutor.submit)
