"""File log /var/log/omve/omve.log (dir 0700, file 0600) and the one-run-at-a-time lock."""

import fcntl
import os
from datetime import datetime
from pathlib import Path
from typing import TextIO

from omve.errors import Busy
from omve.redact import redact

DEFAULT_PATH = Path("/var/log/omve/omve.log")
LOCK_PATH = Path("/run/omve.lock")
_file: TextIO | None = None


def setup(path: Path = DEFAULT_PATH) -> None:
    """Open the log file for appending (creates its dir 0700 and the file 0600, never follows links)."""
    global _file
    close()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    _file = os.fdopen(fd, "a", encoding="utf-8")


def close() -> None:
    """Close the log file if it is open."""
    global _file
    if _file is not None:
        _file.close()
        _file = None


def enabled() -> bool:
    """True when a log file is open."""
    return _file is not None


def write(text: str) -> None:
    """Append text (secrets masked), one timestamped line per line; no-op without a log file."""
    if _file is None:
        return
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    for line in redact(text).splitlines() or [""]:
        _file.write(f"{stamp} {line}\n")
    _file.flush()


class RunLock:
    """Exclusive flock on /run/omve.lock: only one OMVE run at a time (E-BUSY otherwise)."""

    def __init__(self, path: Path = LOCK_PATH) -> None:
        """Remember the lock file path."""
        self.path = path
        self.fd: int | None = None

    def __enter__(self) -> "RunLock":
        """Take the lock or raise Busy."""
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise Busy(["another OMVE run"]) from None
        self.fd = fd
        return self

    def __exit__(self, *exc: object) -> None:
        """Release the lock."""
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None
