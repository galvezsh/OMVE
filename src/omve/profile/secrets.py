"""secrets.env: KEY=value lines (0600), never shown; every value is masked in logs from load on."""

import re
from collections.abc import Iterator, Mapping

from omve.errors import E_PROFILE_DUP, E_PROFILE_VALUE, Problem
from omve.redact import add_secret

FILE = "secrets.env"
KEY = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")


class Secrets(Mapping[str, str]):
    """Read-only secret values; repr and str never show them."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        """Keep a private copy."""
        self._values = dict(values or {})

    def __getitem__(self, key: str) -> str:
        """The value of a secret."""
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        """Secret names."""
        return iter(self._values)

    def __len__(self) -> int:
        """How many secrets."""
        return len(self._values)

    def __repr__(self) -> str:
        """Names only."""
        return f"Secrets({', '.join(sorted(self._values))})"

    __str__ = __repr__

    def __hash__(self) -> int:
        """Hashable by names (the model is frozen)."""
        return hash(tuple(sorted(self._values)))


def parse(text: str) -> tuple[Secrets, list[Problem]]:
    """Parse secrets.env: comments, blank lines, KEY=value, surrounding quotes stripped, no expansion.
    A key with nothing after the = is a secret still to write: it does not count as present."""
    values: dict[str, str] = {}
    problems: list[Problem] = []
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, value = stripped.partition("=")
        key = key.strip().removeprefix("export ").strip()
        if not sep or not KEY.match(key):
            problems.append(
                Problem(FILE, f"line {n}", E_PROFILE_VALUE, "not a KEY=value line (KEY in capitals)")
            )
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key in values:
            problems.append(Problem(FILE, key, E_PROFILE_DUP, f"given twice (line {n})"))
            continue
        if not value:
            continue
        values[key] = value
        add_secret(value)
    return Secrets(values), problems
