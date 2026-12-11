"""system/idle.py: every busy reason, settle, timeout, notifications (AC6)."""

import fcntl
import os
import tempfile
import unittest

from omve import errors
from omve.errors import Busy
from omve.system import idle
from omve.system.idle import Idle, Readers, busy_name


class World:
    """Scripted idle facts; each attribute can be changed between polls."""

    def __init__(self) -> None:
        """An idle OMV machine."""
        self.procs: list[tuple[str, list[str]]] = [("systemd", ["/sbin/init"])]
        self.held: set[str] = set()
        self.state = "running"
        self.omv = True
        self.engined = True
        self.monit = True
        self.sock = True

    def readers(self) -> Readers:
        """Readers looking at this world."""
        return Readers(
            procs=lambda: self.procs,
            lock_free=lambda path: path not in self.held,
            system_state=lambda: self.state,
            omv_installed=lambda: self.omv,
            engined_answers=lambda: self.engined,
            monit_active=lambda: self.monit,
            monit_sock=lambda: self.sock,
        )


class Clock:
    """Fake monotonic clock advanced by sleep; a hook can change the world at each sleep."""

    def __init__(self, hook=None) -> None:
        """Time 0."""
        self.now = 0.0
        self.slept: list[float] = []
        self.hook = hook

    def sleep(self, s: float) -> None:
        """Advance time; run the hook."""
        self.now += s
        self.slept.append(s)
        if self.hook:
            self.hook(self.now)


def make(world: World, clock: Clock, notes: list[str]) -> Idle:
    """Idle with fakes."""
    return Idle(readers=world.readers(), notify=notes.append, clock=lambda: clock.now, sleep=clock.sleep)


class BusyNameTest(unittest.TestCase):
    """Which processes count as busy."""

    def test_names(self) -> None:
        """Binaries, interpreted scripts and truncated comm; unattended-upgrade-shutdown is not busy."""
        cases = [
            (("apt-get", ["apt-get", "install", "x"]), "apt-get"),
            (("apt", ["/usr/bin/apt", "update"]), "apt"),
            (("dpkg", ["/usr/bin/dpkg", "--configure", "-a"]), "dpkg"),
            (("aptitude", ["aptitude"]), "aptitude"),
            (("unattended-upgr", ["/usr/bin/python3", "/usr/bin/unattended-upgrade"]), "unattended-upgrades"),
            (("omv-upgrade", ["/bin/bash", "/usr/sbin/omv-upgrade"]), "omv-upgrade"),
            (("omv-salt", ["/usr/bin/python3", "/usr/sbin/omv-salt", "deploy", "run", "x"]), "omv-salt"),
            (("salt-call", ["/opt/saltstack/salt/bin/python3.10", "/usr/bin/salt-call"]), "salt-call"),
            (("omv-installprox", ["bash", "/usr/sbin/omv-installproxmox"]), "omv-installproxmox"),
            (("omv-aptclean", ["/bin/sh", "/usr/sbin/omv-aptclean"]), "omv-aptclean"),
            (("dpkg", []), "dpkg"),
        ]
        for (comm, argv), want in cases:
            with self.subTest(comm=comm):
                self.assertEqual(busy_name(comm, argv), want)
        for comm, argv in (
            ("unattended-upgr", ["python3", "/usr/share/unattended-upgrades/unattended-upgrade-shutdown"]),
            ("dpkg-query", ["dpkg-query", "-W"]),
            ("vim", ["vim", "apt"]),
            ("sh", ["/bin/sh", "/usr/lib/apt/apt.systemd.daily", "update"]),
            ("python3", ["/usr/bin/python3", "-I", "/root/omve/src/omve/__main__.py", "apply"]),
        ):
            with self.subTest(argv=argv):
                self.assertIsNone(busy_name(comm, argv))


class CheckIdleTest(unittest.TestCase):
    """check_idle(): one reason per busy fact."""

    def test_idle(self) -> None:
        """Nothing busy = empty list."""
        self.assertEqual(make(World(), Clock(), []).check_idle(), [])

    def test_each_reason(self) -> None:
        """Each fact alone gives its reason."""

        def proc_(w: World) -> None:
            w.procs.append(("apt-get", ["apt-get", "update"]))

        def lock(w: World) -> None:
            w.held.add("/var/lib/dpkg/lock-frontend")

        def boot(w: World) -> None:
            w.state = "starting"

        def init(w: World) -> None:
            w.state = "initializing"

        def engined(w: World) -> None:
            w.engined = False

        def sock(w: World) -> None:
            w.sock = False

        for change, reason in (
            (proc_, "apt-get running"),
            (lock, "lock /var/lib/dpkg/lock-frontend"),
            (boot, "system starting"),
            (init, "system initializing"),
            (engined, "omv-engined not answering"),
            (sock, "monit socket missing"),
        ):
            w = World()
            change(w)
            with self.subTest(reason=reason):
                self.assertEqual(make(w, Clock(), []).check_idle(), [reason])

    def test_not_applicable(self) -> None:
        """No OMV: engined not asked; monit inactive: socket not needed; degraded is not booting."""
        w = World()
        w.omv = w.engined = False
        w.monit = w.sock = False
        w.state = "degraded"
        self.assertEqual(make(w, Clock(), []).check_idle(), [])

    def test_duplicates_merged(self) -> None:
        """Two dpkg processes = one reason."""
        w = World()
        w.procs += [("dpkg", ["dpkg"]), ("dpkg", ["dpkg"])]
        self.assertEqual(make(w, Clock(), []).check_idle(), ["dpkg running"])


class WaitIdleTest(unittest.TestCase):
    """wait_idle(): settle, notifications, timeout."""

    def test_idle_needs_settle_polls(self) -> None:
        """Idle at once: returns after `settle` idle polls (one short sleep between)."""
        clock = Clock()
        notes: list[str] = []
        make(World(), clock, notes).wait_idle()
        self.assertEqual((clock.slept, notes), ([1], []))

    def test_waits_until_free_and_notifies_once_per_reason_set(self) -> None:
        """Busy, then other busy, then free: two notes; returns when idle twice in a row."""
        w = World()
        w.procs.append(("apt-get", ["apt-get"]))

        def hook(now: float) -> None:
            if now >= 10:
                w.procs = []
            if 10 <= now < 20:
                w.held = {"/var/lib/dpkg/lock"}
            if now >= 20:
                w.held = set()

        clock = Clock(hook)
        notes: list[str] = []
        make(w, clock, notes).wait_idle()
        self.assertEqual(notes, ["Waiting for: apt-get running", "Waiting for: lock /var/lib/dpkg/lock"])
        self.assertEqual(clock.now, 25)

    def test_flapping_resets_settle(self) -> None:
        """An idle poll followed by a busy one starts the settle count again."""
        w = World()
        seq = iter([True, False, True, True])
        w.readers = lambda: Readers(
            procs=lambda: [] if next(seq) else [("dpkg", ["dpkg"])],
            lock_free=lambda p: True,
            system_state=lambda: "running",
            omv_installed=lambda: False,
            engined_answers=lambda: True,
            monit_active=lambda: False,
            monit_sock=lambda: True,
        )
        clock = Clock()
        make(w, clock, []).wait_idle()
        self.assertEqual(clock.slept, [1, 5, 5])

    def test_timeout(self) -> None:
        """Still busy after the timeout: Busy with the reasons."""
        w = World()
        w.engined = False
        clock = Clock()
        with self.assertRaises(Busy) as cm:
            make(w, clock, []).wait_idle(timeout=60)
        self.assertEqual(cm.exception.code, errors.E_BUSY)
        self.assertEqual(cm.exception.reasons, ["omv-engined not answering"])
        self.assertEqual(clock.now, 60)


class LockFreeTest(unittest.TestCase):
    """The real lock reader on a temp file."""

    def test_lock(self) -> None:
        """Free, held by another process, missing."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "lock")
            self.assertTrue(idle.lock_free(path))
            self.assertFalse(os.path.exists(path))
            open(path, "w").close()
            self.assertTrue(idle.lock_free(path))
            ready_r, ready_w = os.pipe()
            stop_r, stop_w = os.pipe()
            pid = os.fork()
            if pid == 0:  # child holds the lock until told to stop
                fd = os.open(path, os.O_RDWR)
                fcntl.lockf(fd, fcntl.LOCK_EX)
                os.write(ready_w, b"x")
                os.read(stop_r, 1)
                os._exit(0)
            try:
                os.read(ready_r, 1)
                self.assertFalse(idle.lock_free(path))
            finally:
                os.write(stop_w, b"y")
                os.waitpid(pid, 0)
                for fd in (ready_r, ready_w, stop_r, stop_w):
                    os.close(fd)
            self.assertTrue(idle.lock_free(path))


if __name__ == "__main__":
    unittest.main()
