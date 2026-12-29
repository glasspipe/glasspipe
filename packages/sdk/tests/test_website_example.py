"""The website's before/after example must match what redaction really does."""
import html as html_module
import json
import re
from pathlib import Path

import pytest

from glasspipe.redact import PATTERNS, redact

PAGE = Path(__file__).resolve().parents[2] / "web" / "index.html"


def _block(html: str, block_id: str) -> dict:
    text = re.search(rf'id="{block_id}"[^>]*>(.*?)</pre>', html, re.S).group(1)
    return json.loads(re.sub(r"</?(?:mark|u)>", "", text))


def test_website_redaction_example_is_real():
    html = PAGE.read_text()
    assert redact(_block(html, "raw")) == _block(html, "safe")


def test_website_try_it_box_uses_the_real_rules():
    script = PAGE.with_name("site.js").read_text()
    rules = re.findall(r"'\(\?<(\w+)>(.*)\)',", script)
    assert rules
    for name, pattern in rules:
        assert pattern.replace("\\\\", "\\") == PATTERNS[name], name


def test_website_visit_extra_rules_look_like_real_custom_rules():
    script = PAGE.with_name("site.js").read_text()
    assert "[REDACTED:${name}]" in script
    for name, value in {"browser": "Chrome on Mac", "time_zone": "Asia/Tokyo"}.items():
        assert f"redacted('{name}')" in script
        assert name not in PATTERNS  # the page says these two are extra rules
        assert redact(value, {name: re.escape(value)}) == f"[REDACTED:{name}]"


# The sample dashboard shows two of the runs that `glasspipe demo` makes. It has to
# say what the real dashboard says about them. Only times differ from run to run.
def _words(page: str) -> str:
    text = html_module.unescape(re.sub(r"<[^>]+>", " ", page))
    text = re.sub(r"\b(Took|took|in) [\d.]+m?s\b", r"\1 TIME", text)
    return re.sub(r"\s+", " ", text)


@pytest.fixture
def dashboard(db):  # db: a temporary database, never the user's own
    from glasspipe._dashboard import app
    from glasspipe._demo import seed_demo_traces

    seed_demo_traces()
    return app.test_client()


@pytest.mark.parametrize("name, tag, screen", [
    ("research_agent", "v1.2.0", "research"),
    ("support_agent", "Stopped at fetch_account", "support"),
])
def test_website_sample_matches_the_real_dashboard(dashboard, name, tag, screen):
    row = next(r for r in dashboard.get("/").get_data(as_text=True).split('<li class="run"')[1:]
               if f">{name}</a>" in r and tag in r)
    real = dashboard.get(re.search(r'href="(/run/[^"]+)"', row).group(1)).get_data(as_text=True)
    page = PAGE.read_text().split(f'id="screen-{screen}"')[1].split('<div class="screen')[0]

    # The sentence in the list
    assert _words(re.search(r"<p>(.*?)</p>", row, re.S).group(1)).strip() in _words(PAGE.read_text())

    # The same steps, in the same order, with the same kind and mark
    label = re.compile(r'aria-label="(AI call|Tool|Step)">.*?</svg>\s*<span>(\w+)</span>(?:<em>(\w+)</em>)?', re.S)
    steps = label.findall(page.split('class="details"')[0])
    assert steps == label.findall(real.split('id="details"')[0])

    # The same words about each step, and the same data in and out
    shown = page.split('<div class="detail')[2:]
    ids = re.findall(r'hx-get="(/span/[^"]+)"', real)
    assert len(shown) == len(ids)
    for detail, address in zip(shown, ids):
        said = _words(dashboard.get(address).get_data(as_text=True)).replace(" Copy ", " ")
        for part in re.findall(r"<(?:h4|h5|p|dt|dd|pre)\b[^>]*>(.*?)</(?:h4|h5|p|dt|dd|pre)>", detail.split('class="sheet pad"')[0], re.S):
            assert _words(part).strip() in said, part

    # The same costs
    cost = real.split('id="view-cost"')[1].split("</table>")[0]
    for cell in re.findall(r"<td[^>]*>(.*?)</td>", page, re.S):
        assert _words(cell).strip() in _words(cost), cell


def test_website_uses_the_dashboard_icons():
    page = PAGE.read_text()
    drawings = PAGE.parents[1] / "sdk/src/glasspipe/templates/_icons.html"
    real = dict(re.findall(r"'([\w-]+)': '(.*?)',\n", drawings.read_text()))
    shown = re.findall(r'<symbol id="i-([\w-]+)"[^>]*>(.*?)</symbol>', page)
    assert shown
    for name, drawing in shown:
        assert drawing == real[name], name
