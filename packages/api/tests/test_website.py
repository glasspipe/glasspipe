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
    html = (WEB / "index.html").read_text()
    steps = re.findall(r'data-step="([\w-]+)"', html)
    assert steps
    for step in steps:
        assert f'id="step-{step}"' in html, step


def test_deployment_smoke_test_payload_is_accepted():
    payload = json.loads((WEB / "demo_trace.json").read_text())
    client = app.test_client()
    resp = client.post("/v1/share", json=payload)
    assert resp.status_code == 201
    assert client.get(f"/t/{resp.get_json()['id']}").status_code == 200


def test_visit_preview_never_sends_or_stores_anything():
    script = (WEB / "site.js").read_text()
    for way_out in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "localStorage", "sessionStorage", "document.cookie", "indexedDB"):
        assert way_out not in script, way_out


def test_visit_preview_says_it_is_one_and_shows_no_link():
    html = (WEB / "index.html").read_text()
    visit = html.split('id="visit"')[1].split("</section>")[0]
    assert "This is only a preview.</strong> No link was made and nothing was sent." in visit
    assert "glasspipe.dev" not in visit
