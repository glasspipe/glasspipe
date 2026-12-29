"""Redaction utilities — strip secrets and PII from trace data before sharing."""
import json
import os
import re

PATTERNS: dict[str, str] = {
    # Anthropic first: its keys also match the broader OpenAI pattern.
    "anthropic_key":  r"sk-ant-[a-zA-Z0-9\-_]{20,}",
    "openai_key":     r"sk-(?:proj-)?[a-zA-Z0-9_-]{20,}",
    "aws_access_key": r"AKIA[0-9A-Z]{16}",
    "github_token":   r"gh[pousr]_[A-Za-z0-9]{36,}",
    "jwt":            r"eyJ[A-Za-z0-9-_=]+\.[A-Za-z0-9-_=]+\.?[A-Za-z0-9-_.+/=]*",
    "bearer_token":   r"(?i)bearer\s+[a-zA-Z0-9\-._~+/]+=*",
    # Covers  password=x,  token: "a b",  password 'x'  and JSON held inside a
    # string, where the quotes may be escaped:  \"api_key\": \"x\"
    "credential": (
        r"(?i)(?:password|passwd|secret|token|api[_-]?key|auth)"
        r"(?:\\*[\"']?\s*[=:]\s*|\s*(?=[\"']))"
        r"(?:\\*\"[^\"]*\"|\\*'[^']*'|[^\s,;&}\]]+)"
    ),
    "email":          r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
    "credit_card":    r"\b(?:\d{4}[-\s]?){3}\d{4}\b",
    "us_ssn":         r"\b\d{3}-\d{2}-\d{4}\b",
    "phone_us":       r"\b(?:\+?1[-.\s]?)?\(?[0-9]{3}\)?[-.\s]?[0-9]{3}[-.\s]?[0-9]{4}\b",
    "sensitive_param": r"(?:[?&])(?:(?:api[_-]?key|token|secret|key|password|passwd|auth|bearer)(?:=[^&\s\"\']*)?)",
}


def _load_env_patterns() -> dict[str, str]:
    """Read custom patterns. Raises ValueError if they are unusable, so a typo
    can never silently turn off redaction the user is relying on."""
    raw = os.environ.get("GLASSPIPE_REDACT_PATTERNS")
    if not raw:
        return {}
    try:
        patterns = json.loads(raw)
        for pattern in patterns.values():
            re.compile(pattern)
    except (ValueError, TypeError, AttributeError, re.error) as exc:
        raise ValueError(
            f"GLASSPIPE_REDACT_PATTERNS must be a JSON object of name: regex ({exc})"
        ) from exc
    return patterns


def _merged_patterns(custom_patterns: dict | None) -> dict[str, str]:
    return {**PATTERNS, **(custom_patterns or {}), **_load_env_patterns()}


def detect(text: str) -> list[dict]:
    """Scan a string for sensitive patterns.

    Returns a list of matches, each as:
        {"type": str, "match": str, "start": int, "end": int}
    Sorted by start position.
    """
    results = []
    for name, pattern in _merged_patterns(None).items():
        for m in re.finditer(pattern, text):
            results.append({
                "type": name,
                "match": m.group(),
                "start": m.start(),
                "end": m.end(),
            })
    results.sort(key=lambda x: x["start"])
    return results


# Matches whole words at the end of a field name (access_token, clientSecret,
# X-Api-Key). Plurals such as prompt_tokens are counts, not secrets.
_SENSITIVE_KEYS = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|passphrase|secret|token|auth|authorization"
    r"|credentials?|cookie|api_?key|access_?key|private_?key|secret_?key)$"
)
_FULLY_REDACTED = re.compile(r"\[REDACTED:[^\]]+\]")


def _is_sensitive_key(key) -> bool:
    if not isinstance(key, str):
        return False
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    return bool(_SENSITIVE_KEYS.search(re.sub(r"[\s.-]+", "_", words).lower()))


def redact(value, custom_patterns: dict | None = None):
    """Recursively walk dicts/lists, replacing sensitive strings with [REDACTED:type].

    custom_patterns: optional {name: regex} dict merged with PATTERNS.
    GLASSPIPE_REDACT_PATTERNS env var (JSON dict) is also merged.
    """
    patterns = _merged_patterns(custom_patterns)

    def _redact_str(s: str) -> str:
        for name, pattern in patterns.items():
            s = re.sub(pattern, f"[REDACTED:{name}]", s)
        return s

    def _walk(v, sensitive=False):
        if isinstance(v, dict):
            result = {}
            for k, val in v.items():
                new_key = _redact_str(k) if isinstance(k, str) else k
                # Two secrets used as keys may redact to the same text.
                base, n = new_key, 2
                while new_key in result:
                    new_key = f"{base} ({n})"
                    n += 1
                result[new_key] = _walk(val, sensitive or _is_sensitive_key(k))
            return result
        if isinstance(v, (list, tuple)):
            return [_walk(item, sensitive) for item in v]
        if isinstance(v, str):
            redacted = _redact_str(v)
            if sensitive and v and not _FULLY_REDACTED.fullmatch(redacted):
                return "[REDACTED:sensitive_field]"
            return redacted
        if sensitive and v is not None and not isinstance(v, bool):
            return "[REDACTED:sensitive_field]"
        return v

    return _walk(value)


_GENERATED_FIELDS = {"id", "run_id", "parent_span_id", "started_at", "ended_at", "status"}


def redact_trace(trace: dict, custom_patterns: dict | None = None) -> dict:
    """Redact everything a user or library can put text into in a {run, spans}
    payload. Only the fields GlassPipe generates itself are left alone.

    Returns a new dict; the original is not mutated.
    """
    def _clean(record: dict) -> dict:
        return {
            k: v if k in _GENERATED_FIELDS else redact(v, custom_patterns)
            for k, v in record.items()
        }

    return {
        "run": _clean(trace.get("run", {})),
        "spans": [_clean(sp) for sp in trace.get("spans", [])],
    }
