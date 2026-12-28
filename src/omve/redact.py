"""Known secret values and their redaction (used by log, errors and system/proc)."""

import json

MIN_LEN = 4
MASK = "***"
_known: set[str] = set()


def add_secret(value: str | None) -> None:
    """Remember a secret value so it is masked everywhere from now on (short values are ignored),
    also as JSON writes it (\\" and \\u00f1), since OMV's answers are logged as JSON."""
    if value and len(value) >= MIN_LEN:
        _known.update((value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]))


def clear_secrets() -> None:
    """Forget every remembered secret (tests only)."""
    _known.clear()


def redact(text: str, secrets: set[str] | frozenset[str] | None = None) -> str:
    """Return text with every known secret (len >= 4) replaced by ***."""
    values = _known if secrets is None else {s for s in secrets if s and len(s) >= MIN_LEN}
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, MASK)
    return text
