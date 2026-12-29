"""Records replies that arrive piece by piece.

The program gets the client's own stream object and every event on it. We only
put a small listener between the stream and its source, and notice when the
connection is closed.
"""
import functools
import sys
from datetime import datetime, timezone

from glasspipe.instruments._llm import Call, _quietly
from glasspipe.trace import _on_run_end, _outcome

_open: dict[str, set] = {}  # run id -> streams that have not ended yet


class Watch:
    """Follows one stream from its first event to its last."""

    def __init__(self, call: Call) -> None:
        self.call = call
        self.collector = call.reader.collector()
        self.reading = False      # the program is waiting for the next event
        self.unsaved = True
        self.done = False
        self.first_token_ms: float | None = None
        self._mark()
        _open.setdefault(call.run_id, set()).add(self)

    def _mark(self) -> None:
        self.last_event = datetime.now(timezone.utc)
        self.last_event_ms = self.call.elapsed_ms()

    def saw(self, event) -> bool:
        """Note one event. True means: keep it from the program, because it only
        exists because we asked for it."""
        self._mark()
        self.unsaved = True
        has_content = self.collector.add(event)
        if has_content and self.first_token_ms is None:
            self.first_token_ms = self.last_event_ms
        return self.call.asked_for_usage and self.collector.is_usage_only(event)

    def end(self, how: str, exc: BaseException | None = None) -> None:
        if self.done:
            return
        self.done = True
        _open.get(self.call.run_id, set()).discard(self)
        if how != "stopped_early":
            self._mark()
        self._save(how, exc)

    def run_ended(self) -> None:
        """The run is over but this stream is not. Save what there is; if the
        program reads on, the rest is added later."""
        self._save("stopped_early")

    def _save(self, how: str, exc: BaseException | None = None) -> None:
        if not self.unsaved and how == "stopped_early":
            return
        self.unsaved = False
        reply = self.collector.reply()
        if reply.error:
            how = "failed"
        elif how == "stopped_early" and self.collector.finished:
            how = "completed"  # the program had the whole answer and stopped listening
        errors = self.call.error_details(exc) if exc is not None else {}
        self.call.save(
            reply, *_outcome(exc),
            ended_at=self.last_event,
            latency_ms=self.last_event_ms,
            details={"stream_status": how, "time_to_first_token_ms": self.first_token_ms, **errors},
        )


class _Listener:
    def __init__(self, inner, watch: Watch) -> None:
        self._inner = inner
        self._watch = watch

    def __getattr__(self, name):
        if name in ("_inner", "_watch"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def __del__(self):
        if sys is None or sys.is_finalizing():
            return  # Python is shutting down; what we had was saved with the run
        watch = self.__dict__.get("_watch")
        if watch is not None and not watch.done:
            _quietly(watch.end, "stopped_early")


class _SyncListener(_Listener):
    def __iter__(self):
        return self

    def __next__(self):
        watch = self._watch
        watch.reading = True
        try:
            while True:
                event = self._inner.__next__()
                if not _quietly(watch.saw, event):
                    return event
        except StopIteration:
            _quietly(watch.end, "completed")
            raise
        except BaseException as exc:
            _quietly(watch.end, "failed", exc)
            raise
        finally:
            watch.reading = False


class _AsyncListener(_Listener):
    def __aiter__(self):
        return self

    async def __anext__(self):
        watch = self._watch
        watch.reading = True
        try:
            while True:
                event = await self._inner.__anext__()
                if not _quietly(watch.saw, event):
                    return event
        except StopAsyncIteration:
            _quietly(watch.end, "completed")
            raise
        except BaseException as exc:
            _quietly(watch.end, "failed", exc)
            raise
        finally:
            watch.reading = False


def _notice_closing(response, watch: Watch) -> None:
    """Every way of closing a stream ends in response.close() or .aclose()."""
    before = {name: vars(response).get(name) for name in ("close", "aclose")}
    close, aclose = getattr(response, "close", None), getattr(response, "aclose", None)

    def closed():
        for name, own in before.items():  # leave the response as we found it
            vars(response).pop(name, None)
            if own is not None:
                setattr(response, name, own)
        # The client also closes the connection itself after the last event, while
        # the program is still reading. The listener handles that case.
        if not watch.reading:
            watch.end("stopped_early")

    if callable(close):
        @functools.wraps(close, updated=())
        def noticed_close():
            _quietly(closed)
            return close()

        response.close = noticed_close

    if callable(aclose):
        @functools.wraps(aclose, updated=())
        async def noticed_aclose():
            _quietly(closed)
            return await aclose()

        response.aclose = noticed_aclose


def follow(call: Call, stream) -> bool:
    """Start recording a stream. False if it is not a kind we know."""
    source = getattr(stream, "_iterator", None)
    if hasattr(source, "__anext__"):
        listener = _AsyncListener
    elif hasattr(source, "__next__"):
        listener = _SyncListener
    else:
        return False
    watch = Watch(call)
    stream._iterator = listener(source, watch)
    response = getattr(stream, "response", None)
    if response is not None:
        _quietly(_notice_closing, response, watch)
    return True


@_on_run_end.append
def _save_open_streams(run_id: str) -> None:
    for watch in list(_open.pop(run_id, ())):
        _quietly(watch.run_ended)
