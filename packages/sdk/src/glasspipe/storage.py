"""Persistence layer — SQLAlchemy 2.x ORM models and DB write functions."""
import atexit
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import DateTime, Index, String, Text, create_engine, insert, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

UTC = timezone.utc


# ---------------------------------------------------------------------------
# ORM models
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    pass


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    agent_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class Span(Base):
    __tablename__ = "spans"
    __table_args__ = (Index("ix_spans_run_id", "run_id"),)

    id: Mapped[str] = mapped_column(String(12), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(12), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(12), nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# Engine / session
# ---------------------------------------------------------------------------

def _db_path() -> str:
    override = os.environ.get("GLASSPIPE_DB_PATH")
    if override:
        return override
    default = Path.home() / ".glasspipe" / "traces.db"
    default.parent.mkdir(parents=True, exist_ok=True)
    return str(default)


class _Database:
    """An open database file. Opening it once instead of for every step is what
    keeps recording fast."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.engine = create_engine(f"sqlite:///{path}")
        self.ready = False
        self.file: tuple | None = None

    def file_was_replaced(self) -> bool:
        # Someone may delete the file while the program runs. An open connection
        # would then keep writing to a file that nobody can see any more.
        return self.file is not None and _file_id(self.path) != self.file


_databases: dict[str, _Database] = {}
_databases_lock = threading.RLock()
_write_lock = threading.RLock()  # SQLite takes one writer at a time
_from_parent_process: list = []


def _file_id(path: str) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


def _database() -> _Database:
    path = _db_path()
    with _databases_lock:
        database = _databases.get(path)
        if database is not None and database.file_was_replaced():
            database.engine.dispose()
            database = None
        if database is None:
            database = _databases[path] = _Database(path)
        return database


def _after_fork() -> None:
    """A forked process must not touch its parent's connections, not even to
    close them. Keep them aside untouched and start fresh."""
    global _databases, _databases_lock, _write_lock
    _from_parent_process.append(_databases)
    _databases = {}
    _databases_lock = threading.RLock()
    _write_lock = threading.RLock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


@atexit.register
def _close_all() -> None:
    for database in list(_databases.values()):
        database.engine.dispose()


def get_engine():
    return _database().engine


def get_session() -> Session:
    return Session(get_engine())


def init_db() -> None:
    """Create the tables if needed. Cheap to call again."""
    _ready_database()


def _ready_database() -> _Database:
    database = _database()
    if database.ready:
        return database
    with _write_lock:
        if not database.ready:
            try:
                Base.metadata.create_all(database.engine)
            except OperationalError:
                # Another process created the tables at the same moment.
                Base.metadata.create_all(database.engine)
            with database.engine.connect() as conn:
                try:
                    conn.execute(text("ALTER TABLE runs ADD COLUMN agent_version TEXT"))
                    conn.commit()
                except OperationalError:
                    pass  # column already exists (pre-0.1.5 DBs get it added once)
            database.file = _file_id(database.path)
            database.ready = True
    return database


def _write(statement) -> None:
    with _write_lock, _ready_database().engine.begin() as conn:
        conn.execute(statement)


# ---------------------------------------------------------------------------
# JSON safety
# ---------------------------------------------------------------------------

def _describe(value) -> str:
    try:
        return repr(value)
    except Exception:
        return f"<{type(value).__name__}: could not be shown>"


def _simplify(value):
    """Turn one value that JSON cannot hold into something it can."""
    dump = getattr(value, "model_dump", None)  # replies from the AI clients
    if callable(dump) and not isinstance(value, type):
        try:
            return dump(mode="json", exclude_none=True)
        except Exception:
            pass
    return _describe(value)


def _safe_json(obj) -> str | None:
    if obj is None:
        return None
    try:
        return json.dumps(obj)
    except Exception:
        pass
    try:
        # Keep the overall shape; only the unusual values become text.
        return json.dumps(obj, default=_simplify)
    except Exception:
        return json.dumps(_describe(obj))


def _metadata_json(metadata) -> str | None:
    """Metadata is always stored as an object, because every page that reads it
    looks things up by name. Anything else is kept under the key "value"."""
    if metadata is None:
        return None
    if isinstance(metadata, dict):
        text_form = _safe_json(metadata)
        if text_form.startswith("{"):
            return text_form
        return json.dumps({"value": json.loads(text_form)})
    return _safe_json({"value": metadata})


# ---------------------------------------------------------------------------
# Write helpers
# ---------------------------------------------------------------------------

def write_run_start(run_id: str, name: str, agent_version: str | None = None) -> None:
    _write(insert(Run).values(
        id=run_id,
        name=name,
        agent_version=agent_version,
        started_at=datetime.now(UTC),
        status="running",
    ))


def write_run_end(run_id: str, status: str, error_message: str | None = None, metadata=None) -> None:
    _write(update(Run).where(Run.id == run_id).values(
        ended_at=datetime.now(UTC),
        status=status,
        error_message=error_message,
        metadata_json=_metadata_json(metadata),
    ))


def write_span_start(
    span_id: str,
    run_id: str,
    parent_span_id: str | None,
    kind: str,
    name: str,
    input=None,
) -> None:
    _write(insert(Span).values(
        id=span_id,
        run_id=run_id,
        parent_span_id=parent_span_id,
        kind=kind,
        name=name,
        started_at=datetime.now(UTC),
        status="running",
        input_json=_safe_json(input),
    ))


def write_span_end(
    span_id: str,
    status: str,
    input=None,
    output=None,
    metadata=None,
    error_message: str | None = None,
    ended_at: datetime | None = None,
) -> None:
    """Without an ``input``, one saved by write_span_start stays as it is."""
    values = {
        "ended_at": ended_at or datetime.now(UTC),
        "status": status,
        "error_message": error_message,
        "output_json": _safe_json(output),
        "metadata_json": _metadata_json(metadata),
    }
    if input is not None:
        values["input_json"] = _safe_json(input)
    _write(update(Span).where(Span.id == span_id).values(**values))
