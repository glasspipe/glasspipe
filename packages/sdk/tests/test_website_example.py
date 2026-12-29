"""The website's before/after example must match what redaction really does."""
import json
import re
from pathlib import Path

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
