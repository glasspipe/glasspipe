"""Saving must be quick, and safe with threads, forks and moved files."""
import json
import os
import sqlite3
import sys
import threading

import pytest

from glasspipe import span, storage, trace


def _agent(steps=3):
    @trace
    def agent():
        for n in range(steps):
            with span(f"step-{n}") as s:
                s.record(output=n)
    return agent


def test_connections_are_reused(db, monkeypatch):
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: opened.append(a) or real(*a, **k))
    monkeypatch.setattr(sqlite3.dbapi2, "connect", sqlite3.connect)
    _agent(steps=50)()
    assert 1 <= len(opened) <= 3
    monkeypatch.undo()


def test_many_threads_lose_nothing(db):
    @trace
    def agent():
        def work():
            for _ in range(10):
                with span("step"):
                    pass

        threads = [threading.Thread(target=work) for _ in range(24)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    agent()
    assert len(db.spans) == 240
    assert {s["status"] for s in db.spans} == {"ok"}


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_a_forked_process_uses_its_own_connection(db):
    @trace
    def agent():
        with span("before"):
            pass
        parents_engine = storage.get_engine()
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                with span("child"):
                    pass
                code = 0 if storage.get_engine() is not parents_engine else 2
            finally:
                os._exit(code)
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
        with span("after"):
            pass

    agent()
    assert {s["name"] for s in db.spans} == {"before", "child", "after"}
    assert {s["status"] for s in db.spans} == {"ok"}


def test_recording_continues_after_the_file_is_deleted(db):
    _agent()()
    os.remove(db.path)
    _agent()()
    assert len(db.runs) == 1
    assert len(db.spans) == 3


def test_a_database_from_an_old_version_still_works(db):
    conn = sqlite3.connect(db.path)
    conn.executescript("""
        CREATE TABLE runs (id VARCHAR(12) PRIMARY KEY, name TEXT NOT NULL, started_at DATETIME NOT NULL,
            ended_at DATETIME, status TEXT NOT NULL, error_message TEXT, metadata_json TEXT);
        INSERT INTO runs VALUES ('old', 'old_run', '2026-01-01 00:00:00.000000', NULL, 'ok', NULL, NULL);
    """)
    conn.close()
    _agent()()
    assert {r["name"] for r in db.runs} == {"old_run", "agent"}
    assert "agent_version" in db.runs[0]


def test_the_table_layout_has_not_changed(db):
    _agent()()
    conn = sqlite3.connect(db.path)
    columns = {t: [c[1] for c in conn.execute(f"PRAGMA table_info({t})")] for t in ("runs", "spans")}
    conn.close()
    assert columns == {
        "runs": ["id", "name", "agent_version", "started_at", "ended_at", "status",
                 "error_message", "metadata_json"],
        "spans": ["id", "run_id", "parent_span_id", "kind", "name", "started_at", "ended_at",
                  "status", "error_message", "input_json", "output_json", "metadata_json"],
    }


def test_a_database_that_cannot_be_opened_never_stops_the_program(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GLASSPIPE_DB_PATH", str(tmp_path / "missing" / "folder" / "x.db"))

    @trace
    def agent():
        with span("step"):
            return "done"

    assert agent() == "done"
    assert "storage error" in capsys.readouterr().err


def test_a_write_that_interrupts_another_write_waits(db):
    """Python may clean up a dropped stream in the middle of a write."""
    from glasspipe.trace import _safe_write

    order = []

    def outer():
        _safe_write(order.append, "inner")
        order.append("outer")

    _safe_write(outer)
    assert order == ["outer", "inner"]
