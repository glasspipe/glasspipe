"""What leaves the machine: redaction of the full payload, and the review step."""
import json
import re

import pytest

from glasspipe import span, trace
from glasspipe.redact import redact
from glasspipe.share import ShareError, prepare_share, share_run

FAKE_KEY = "sk-ant-" + "FAKE" * 8


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("GLASSPIPE_DB_PATH", str(tmp_path / "share.db"))
    monkeypatch.setenv("GLASSPIPE_SHARE_API", "mock")


def _last_run_id():
    from sqlalchemy import select
    from glasspipe.storage import Run, get_session

    with get_session() as session:
        return session.execute(
            select(Run.id).order_by(Run.started_at.desc())
        ).scalars().first()


@pytest.fixture()
def leaky_run(db):
    @trace(name=f"agent {FAKE_KEY}")
    def agent():
        with span(f"step {FAKE_KEY}") as s:
            s.record(
                input={"access_token": "plainvalue1", "nested": {"clientSecret": "plainvalue2"}},
                output='{"password": "plainvalue3"}',
                metadata={"note": FAKE_KEY},
            )
        raise ValueError(f"bad key {FAKE_KEY}")

    with pytest.raises(ValueError):
        agent()
    return _last_run_id()


def test_no_secret_survives_anywhere_in_payload(leaky_run):
    payload, _ = prepare_share(leaky_run)
    text = json.dumps(payload)
    for secret in (FAKE_KEY, "plainvalue1", "plainvalue2", "plainvalue3"):
        assert secret not in text


def test_generated_fields_are_left_alone(leaky_run):
    payload, _ = prepare_share(leaky_run)
    assert payload["run"]["id"] == leaky_run
    assert payload["spans"][0]["run_id"] == leaky_run
    assert "REDACTED" not in payload["run"]["started_at"]


@pytest.mark.parametrize("key", [
    "access_token", "refreshToken", "client_secret", "X-Api-Key", "DB_PASSWORD",
    "Authorization", "aws_secret_access_key", "private_key", "credentials",
])
def test_secret_field_names(key):
    assert "plain" not in json.dumps(redact({key: "plain"}))
    assert "plain" not in json.dumps(redact({key: {"value": ["plain"]}}))


def test_numeric_secret_is_hidden_but_counts_are_not():
    assert redact({"password": 123456}) == {"password": "[REDACTED:sensitive_field]"}
    counts = {"prompt_tokens": 12, "completion_tokens": 3, "max_tokens": 99, "author": "Ann"}
    assert redact(counts) == counts


def test_partly_matching_secret_field_is_fully_hidden():
    out = redact({"secret": "me@example.com and the rest"})
    assert out == {"secret": "[REDACTED:sensitive_field]"}


def test_secrets_used_as_keys_are_hidden_without_losing_entries():
    out = redact({"a@example.com": 1, "b@example.com": 2})
    assert "example.com" not in json.dumps(out)
    assert sorted(out.values()) == [1, 2]


@pytest.mark.parametrize("text", [
    'password=hunter2', 'password: "hunter2 x"', '{"api_key": "hunter2"}',
    '{\\"api_key\\": \\"hunter2\\"}', "token = 'hunter2'",
])
def test_credentials_inside_text(text):
    assert "hunter2" not in redact(text)


@pytest.mark.parametrize("value", ["not json", '["list"]', '{"x": "("}', '{"x": 5}'])
def test_broken_custom_patterns_stop_the_share(leaky_run, monkeypatch, value):
    monkeypatch.setenv("GLASSPIPE_REDACT_PATTERNS", value)
    with pytest.raises(ShareError, match="GLASSPIPE_REDACT_PATTERNS"):
        share_run(leaky_run)


# --- dashboard review step ------------------------------------------------

@pytest.fixture()
def client(leaky_run):
    from glasspipe._dashboard import app

    return app.test_client()


def _digest(html):
    return re.search(r'"digest": "([0-9a-f]{64})"', html).group(1)


def test_preview_shows_error_and_details_redacted(client, leaky_run):
    html = client.get(f"/share/preview/{leaky_run}").get_data(as_text=True)
    assert "<span>Error</span></h4>" in html and "<span>Extra details</span></h4>" in html
    assert FAKE_KEY not in html and "plainvalue" not in html


def test_confirm_requires_a_review(client, leaky_run):
    resp = client.post(f"/share/confirm/{leaky_run}")
    assert resp.status_code == 400
    assert "glasspipe.dev/t/" not in resp.get_data(as_text=True)


def test_confirm_refuses_a_run_that_changed_after_review(client, leaky_run):
    from sqlalchemy import update
    from glasspipe.storage import Run, get_session

    digest = _digest(client.get(f"/share/preview/{leaky_run}").get_data(as_text=True))
    with get_session() as session:
        session.execute(update(Run).values(error_message="something new"))
        session.commit()
    html = client.post(
        f"/share/confirm/{leaky_run}", data={"digest": digest}
    ).get_data(as_text=True)
    assert "changed after you reviewed it" in html
    assert "glasspipe.dev/t/" not in html
