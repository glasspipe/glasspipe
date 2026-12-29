"""The static site: every local file it points to exists, and docs samples work."""
import json
import re
from pathlib import Path

from api.index import app

WEB = Path(__file__).resolve().parents[2] / "web"


def test_local_links_and_files_exist():
    html = (WEB / "index.html").read_text()
    for ref in re.findall(r'(?:href|src)="([/#][^"]*)"', html):
        if ref.startswith("#"):
            assert f'id="{ref[1:]}"' in html, ref
        elif ref != "/":
            assert (WEB / ref.lstrip("/")).is_file(), ref
    assert (WEB / "og-image.jpg").is_file()


def test_every_sample_step_has_details():
    steps = set(re.findall(r'data-step="(\w+)"', (WEB / "index.html").read_text()))
    script = (WEB / "site.js").read_text()
    assert steps
    for step in steps:
        assert re.search(rf"^  {step}: ", script, re.M), step


def test_deployment_smoke_test_payload_is_accepted():
    payload = json.loads((WEB / "demo_trace.json").read_text())
    client = app.test_client()
    resp = client.post("/v1/share", json=payload)
    assert resp.status_code == 201
    assert client.get(f"/t/{resp.get_json()['id']}").status_code == 200
