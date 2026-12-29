"""Shared fixtures. Every test here records to its own temporary database."""
import json
import sqlite3

import pytest


class RecordedDB:
    """Reads back what was recorded, exactly as the dashboard would find it."""

    def __init__(self, path: str) -> None:
        self.path = path

    def _rows(self, table: str) -> list[dict]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY started_at, rowid")]
        finally:
            conn.close()
        for row in rows:
            for column in ("input", "output", "metadata"):
                raw = row.get(f"{column}_json")
                row[column] = json.loads(raw) if raw else None
        return rows

    @property
    def runs(self) -> list[dict]:
        return self._rows("runs")

    @property
    def spans(self) -> list[dict]:
        return self._rows("spans")

    @property
    def run(self) -> dict:
        (only,) = self.runs
        return only

    def span(self, name: str) -> dict:
        (only,) = [s for s in self.spans if s["name"] == name]
        return only


@pytest.fixture()
def db(tmp_path, monkeypatch) -> RecordedDB:
    path = str(tmp_path / "recorded.db")
    monkeypatch.setenv("GLASSPIPE_DB_PATH", path)
    return RecordedDB(path)
