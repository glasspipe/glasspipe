"""When the database is down, people get a clear message, never a raw 500."""
import os
import socket
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from api.index import app
import app as service
import database
from models import SharedTrace

ROOT = Path(__file__).resolve().parents[3]
T0, T1 = "2026-06-16T00:00:00", "2026-06-16T00:00:01"
PAYLOAD = {"run": {"name": "agent", "status": "ok", "started_at": T0, "ended_at": T1}, "spans": []}
SECRET = "hunter2"


@pytest.fixture()
def client():
    return app.test_client()


@pytest.fixture()
def use_database(monkeypatch):
    def switch(address):
        monkeypatch.setenv("DATABASE_URL", address)
        monkeypatch.setattr(database, "_engine", None)
        monkeypatch.setattr(database, "_tables_ready", False)
    return switch


def _share(client):
    resp = client.post("/v1/share", json=PAYLOAD)
    assert resp.status_code == 201
    return resp.get_json()


def _assert_all_down(client):
    for path in ("/t/abc123", "/t/abc123/embed"):
        resp = client.get(path)
        page = resp.get_data(as_text=True)
        assert resp.status_code == 503
        assert resp.mimetype == "text/html"
        assert "temporarily down" in page and "try again soon" in page
        assert "/static/" not in page  # must not need anything else to load
        assert resp.headers["Retry-After"] and resp.headers["Cache-Control"] == "no-store"

    for resp in (
        client.get("/v1/trace/abc123"),
        client.delete("/v1/trace/abc123?token=x"),
        client.post("/v1/share", json=PAYLOAD),
    ):
        assert resp.status_code == 503
        assert "temporarily down" in resp.get_json()["error"]

    health = client.get("/health")
    assert health.status_code == 503
    assert health.get_json()["status"] == "unavailable"
    assert set(health.get_json()) == {"status", "error", "timestamp"}


@pytest.mark.parametrize("address", [
    "sqlite:////no/such/folder/x.db",       # cannot be opened
    "",                                     # setting left empty
    f"not an address {SECRET}",
    f"postgresql://u:{SECRET}@host:port/x",  # malformed
])
def test_unusable_database(client, use_database, caplog, address):
    use_database(address)
    _assert_all_down(client)
    assert SECRET not in caplog.text


def test_refused_connection(client, use_database):
    pytest.importorskip("psycopg2")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    use_database(f"postgres://u:{SECRET}@127.0.0.1:{port}/x")
    _assert_all_down(client)


def test_database_that_never_answers(client, use_database, monkeypatch):
    pytest.importorskip("psycopg2")
    monkeypatch.setattr(database, "WAIT_SECONDS", 0.2)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(20)  # connections are accepted, then nothing is ever said
        use_database(f"postgresql://u:p@127.0.0.1:{s.getsockname()[1]}/x")
        started = time.monotonic()
        _assert_all_down(client)
    assert time.monotonic() - started < 5


def test_works_again_once_the_database_is_back(client, use_database, tmp_path):
    folder = tmp_path / "later"
    use_database(f"sqlite:///{folder}/x.db")
    assert client.get("/health").status_code == 503
    folder.mkdir()
    assert client.get("/health").status_code == 200
    assert client.get(f"/t/{_share(client)['id']}").status_code == 200


def test_new_empty_database_says_not_found(client, use_database, tmp_path):
    use_database(f"sqlite:///{tmp_path}/new.db")
    assert client.get("/t/abc123").status_code == 404


@pytest.mark.parametrize("address", ["postgresql://u:p@127.0.0.1:1/x", "", "nonsense"])
def test_starting_up_never_needs_the_database(address):
    env = {**os.environ, "DATABASE_URL": address}
    subprocess.run([sys.executable, "-c", "import api.index"], cwd=ROOT, env=env, check=True)


@pytest.mark.parametrize("address, ssl", [
    ("postgres://u:p@db.example.com:6543/x", "require"),
    ("postgresql://u:p@db.example.com:6543/x?pgbouncer=true", "require"),
    ("postgresql://u:p@db.example.com/x?sslmode=verify-full", "verify-full"),
    ("postgresql://u:p@db.railway.internal/x", "disable"),
])
def test_postgres_addresses(address, ssl):
    pytest.importorskip("psycopg2")
    url = database.build_engine(address).url
    assert url.drivername == "postgresql+psycopg2"
    assert dict(url.query) == {"sslmode": ssl}


# --- things that must keep working -----------------------------------------

def _views(trace_id):
    with service._get_session() as session:
        return session.get(SharedTrace, trace_id).view_count


def test_views_are_counted(client):
    trace_id = _share(client)["id"]
    client.get(f"/t/{trace_id}")
    client.get(f"/t/{trace_id}/embed")
    client.get(f"/v1/trace/{trace_id}")  # the JSON endpoint is not a view
    assert _views(trace_id) == 2


def test_page_opens_even_when_the_view_cannot_be_counted(client, use_database, tmp_path):
    use_database(f"sqlite:///{tmp_path}/x.db")
    trace_id = _share(client)["id"]
    with service._get_session() as session:
        session.execute(text(
            "CREATE TRIGGER read_only BEFORE UPDATE ON shared_traces "
            "BEGIN SELECT RAISE(ABORT, 'read only'); END"
        ))
        session.commit()
    resp = client.get(f"/t/{trace_id}")
    assert resp.status_code == 200
    assert f"TRACE-{trace_id}" in resp.get_data(as_text=True)
    assert _views(trace_id) == 0


def test_expired_and_pinned_traces(client, monkeypatch):
    trace_id = _share(client)["id"]
    with service._get_session() as session:
        session.get(SharedTrace, trace_id).expires_at = service._utcnow() - timedelta(days=1)
        session.commit()
    paths = (f"/t/{trace_id}", f"/t/{trace_id}/embed", f"/v1/trace/{trace_id}")
    assert [client.get(p).status_code for p in paths] == [410, 410, 410]
    monkeypatch.setattr(service, "_PINNED_IDS", {trace_id})
    assert [client.get(p).status_code for p in paths] == [200, 200, 200]


def test_only_the_delete_token_removes_a_trace(client):
    shared = _share(client)
    url = f"/v1/trace/{shared['id']}"
    assert client.delete(url).status_code == 401
    assert client.delete(f"{url}?token=wrong").status_code == 403
    assert client.get(url).status_code == 200
    assert client.delete(url, headers={"X-Delete-Token": shared["delete_token"]}).status_code == 200
    assert client.get(url).status_code == 404
    assert client.delete(f"{url}?token={shared['delete_token']}").status_code == 404


@pytest.mark.parametrize("trace_id", ["%00", "a%00b", "%F0%9F%98%80", "toolong", "abc"])
def test_impossible_ids_are_not_found(client, trace_id):
    assert client.get(f"/t/{trace_id}").status_code == 404
    assert client.get(f"/v1/trace/{trace_id}").status_code == 404
