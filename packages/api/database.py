"""Database access for the share service.

The service runs as short-lived serverless functions in front of a hosted
Postgres that can be paused, slow or gone. So nothing here runs at import time,
no wait is unlimited, and every failure reaches app.py as either SQLAlchemyError
or DatabaseUnavailable, which it turns into a friendly 503.
"""
import os
import select

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from models import Base

# Longest silence we accept from the database, in seconds. The SDK gives up on
# an upload after 10, so we must answer well before that.
WAIT_SECONDS = 4

# Options some providers add to the address for other tools. Postgres's own
# client library refuses to connect when it sees them.
_FOREIGN_OPTIONS = ["pgbouncer", "supa"]

_engine: Engine | None = None
_tables_ready = False


class DatabaseUnavailable(Exception):
    """The database settings are unusable, so there is nothing to connect to."""


def _wait(conn) -> None:
    """psycopg2 wait callback: like its own wait_select, but it gives up.

    Used for connecting too, where it replaces connect_timeout. Without it, a
    pooler that accepts us but has no database behind it would hang a request.
    """
    import psycopg2
    from psycopg2 import extensions

    while (state := conn.poll()) != extensions.POLL_OK:
        fd = [conn.fileno()]
        reading = state == extensions.POLL_READ
        ready = select.select(fd if reading else [], [] if reading else fd, [], WAIT_SECONDS)
        if not any(ready):
            raise psycopg2.OperationalError(f"no answer from the database in {WAIT_SECONDS}s")


def build_engine(address: str) -> Engine:
    # hide_parameters keeps trace content and delete tokens out of error logs.
    url = make_url(address.strip().replace("postgres://", "postgresql://", 1))
    if url.get_backend_name() != "postgresql":
        return create_engine(url, hide_parameters=True)

    from psycopg2 import extensions
    extensions.set_wait_callback(_wait)

    url = url.difference_update_query(_FOREIGN_OPTIONS)
    if "sslmode" not in url.query:
        internal = (url.host or "").endswith(".railway.internal")
        url = url.update_query_dict({"sslmode": "disable" if internal else "require"})
    return create_engine(
        # Name the driver: SQLAlchemy 2.1 changed its default to one we don't ship.
        url.set(drivername="postgresql+psycopg2"),
        # One connection per request, closed after it. The hosted pooler does the
        # sharing; a paused function would only hold on to connections that die.
        poolclass=NullPool,
        hide_parameters=True,
    )


def _get_engine() -> Engine:
    global _engine
    if _engine is None:
        try:
            _engine = build_engine(os.environ.get("DATABASE_URL", "sqlite:///glasspipe_shares.db"))
        except Exception as exc:
            # Only the type: the message can contain the address and password.
            raise DatabaseUnavailable(f"DATABASE_URL is unusable ({type(exc).__name__})") from None
    return _engine


def get_session() -> Session:
    """A session on a database that has our table (a new one starts empty)."""
    global _tables_ready
    engine = _get_engine()
    if not _tables_ready:
        Base.metadata.create_all(engine)
        _tables_ready = True
    return Session(engine)
