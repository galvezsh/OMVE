"""Wait until the system is idle: no apt/dpkg/salt runs, package locks free, boot finished,
omv-engined and monit answering (AC6). Readers are injectable so every reason is testable."""

import fcntl
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from omve.errors import Busy, OmveError
from omve.system import proc

BUSY_NAMES = (
    "apt",
    "apt-get",
    "aptitude",
    "dpkg",
    "omv-upgrade",
    "omv-salt",
    "salt-call",
    "omv-installproxmox",
    "omv-aptclean",
)
UNATTENDED = ("unattended-upgrade", "unattended-upgrades")
INTERPRETERS = ("python3", "python", "bash", "sh", "dash", "perl")
COMM_LEN = 15  # the kernel truncates /proc/<pid>/comm to 15 characters
LOCKS = (
    "/var/lib/dpkg/lock-frontend",
    "/var/lib/dpkg/lock",
    "/var/lib/apt/lists/lock",
    "/var/cache/apt/archives/lock",
)
BOOTING = ("initializing", "starting")
ENGINED = "/usr/sbin/omv-engined"
MONIT_SOCK = "/run/monit.sock"
RPC_TIMEOUT = 10


def busy_name(comm: str, argv: list[str]) -> str | None:
    """The package/salt tool a process is (argv[0], or argv[1] of an interpreter), or None.

    Exact names only: unattended-upgrade-shutdown (always running on Debian) is not busy.
    """
    names = [comm] if not argv else [os.path.basename(argv[0])]
    if len(argv) > 1 and names[0].rstrip("0123456789.") in INTERPRETERS:
        names.append(os.path.basename(argv[1]))
    if len(comm) < COMM_LEN:  # comm is complete: also catches an odd argv[0]
        names.append(comm)
    for name in names:
        if name in BUSY_NAMES:
            return name
        if name in UNATTENDED:
            return "unattended-upgrades"
    return None


def read_procs() -> Iterable[tuple[str, list[str]]]:
    """(comm, argv) of every process but this one; processes that vanish are skipped."""
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            comm = (entry / "comm").read_text().strip()
            argv = [a for a in (entry / "cmdline").read_bytes().decode(errors="replace").split("\0") if a]
        except OSError:
            continue
        yield comm, argv


def lock_free(path: str) -> bool:
    """True when nobody holds the fcntl lock on path (a missing file is free; never created)."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError:
        return True
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    else:
        fcntl.lockf(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


def system_state() -> str:
    """Output of `systemctl is-system-running` (running, degraded, starting, ...)."""
    return proc.run(["systemctl", "is-system-running"], check=False, quiet=True, timeout=30).out.strip()


def engined_answers() -> bool:
    """True when omv-engined answers Config.isDirty within 10 s."""
    try:
        r = proc.run(
            ["omv-rpc", "-u", "admin", "Config", "isDirty", "{}"],
            check=False,
            quiet=True,
            timeout=RPC_TIMEOUT,
        )
    except OmveError:
        return False
    return r.rc == 0


def monit_active() -> bool:
    """True when monit.service is active."""
    return (
        proc.run(["systemctl", "is-active", "--quiet", "monit"], check=False, quiet=True, timeout=30).rc == 0
    )


@dataclass
class Readers:
    """Where the idle facts come from (replaced by fakes in tests)."""

    procs: Callable[[], Iterable[tuple[str, list[str]]]] = read_procs
    lock_free: Callable[[str], bool] = lock_free
    system_state: Callable[[], str] = system_state
    omv_installed: Callable[[], bool] = lambda: os.path.exists(ENGINED)
    engined_answers: Callable[[], bool] = engined_answers
    monit_active: Callable[[], bool] = monit_active
    monit_sock: Callable[[], bool] = lambda: os.path.exists(MONIT_SOCK)


@dataclass
class Idle:
    """check_idle() lists what is busy; wait_idle() waits until nothing is, or raises Busy."""

    readers: Readers = field(default_factory=Readers)
    notify: Callable[[str], None] = print
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep

    def check_idle(self) -> list[str]:
        """What keeps the system busy now (empty list = idle)."""
        r = self.readers
        reasons = sorted({f"{name} running" for comm, argv in r.procs() if (name := busy_name(comm, argv))})
        reasons += [f"lock {path}" for path in LOCKS if not r.lock_free(path)]
        state = r.system_state()
        if state in BOOTING:
            reasons.append(f"system {state}")
        if r.omv_installed() and not r.engined_answers():
            reasons.append("omv-engined not answering")
        if r.monit_active() and not r.monit_sock():
            reasons.append("monit socket missing")
        return reasons

    def wait_idle(
        self, timeout: float = 1800, settle: int = 2, interval: float = 5, settle_interval: float = 1
    ) -> None:
        """Return once idle in `settle` polls in a row; say what it waits for; Busy after timeout.

        Settle polls are settle_interval apart, or interval apart once something was busy in this
        wait (a short gap between two apt runs of one script must not look idle).
        """
        deadline = self.clock() + timeout
        streak = 0
        shown: list[str] | None = None
        while True:
            reasons = self.check_idle()
            if not reasons:
                streak += 1
                if streak >= settle:
                    return
            else:
                streak = 0
                if reasons != shown:
                    self.notify("Waiting for: " + ", ".join(reasons))
                    shown = reasons
            if self.clock() >= deadline:
                raise Busy(reasons or ["system not idle long enough"])
            self.sleep(settle_interval if shown is None else interval)
