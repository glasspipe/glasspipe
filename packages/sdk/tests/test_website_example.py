"""The website's before/after example must match what redaction really does."""
import json
import re
from pathlib import Path

from glasspipe.redact import redact

PAGE = Path(__file__).resolve().parents[2] / "web" / "index.html"


def _block(html: str, block_id: str) -> dict:
    text = re.search(rf'id="{block_id}"[^>]*>(.*?)</pre>', html, re.S).group(1)
    return json.loads(re.sub(r"</?(?:mark|u)>", "", text))


def test_website_redaction_example_is_real():
    html = PAGE.read_text()
    assert redact(_block(html, "raw")) == _block(html, "safe")
