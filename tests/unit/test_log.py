"""log.py: file permissions, redaction, run lock."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

from omve import errors, log
from omve.errors import Busy
from omve.redact import add_secret, clear_secrets


class LogTest(unittest.TestCase):
    """The log file."""

    def setUp(self) -> None:
        """Temp dir."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        """Close log, forget secrets."""
        log.close()
        clear_secrets()
        self.tmp.cleanup()

    def test_modes(self) -> None:
        """Dir 0700 and file 0600, also when they existed with looser modes."""
        d = self.root / "omve"
        d.mkdir(mode=0o755)
        (d / "omve.log").write_text("")
        os.chmod(d / "omve.log", 0o644)
        log.setup(d / "omve.log")
        log.write("x")
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((d / "omve.log").stat().st_mode), 0o600)

    def test_no_symlink(self) -> None:
        """A symlink in place of the log file is refused."""
        d = self.root / "omve"
        d.mkdir()
        (d / "omve.log").symlink_to(self.root / "elsewhere")
        with self.assertRaises(OSError):
            log.setup(d / "omve.log")

    def test_lines_and_redaction(self) -> None:
        """Every line is timestamped; secrets are masked; no file = no-op."""
        log.write("before setup is ignored")
        self.assertFalse(log.enabled())
        f = self.root / "omve.log"
        log.setup(f)
        add_secret("pa55word")
        log.write("one pa55word\ntwo")
        lines = f.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d one \*\*\*$")
        self.assertTrue(lines[1].endswith(" two"))


class RunLockTest(unittest.TestCase):
    """One run at a time."""

    def test_second_lock_is_busy(self) -> None:
        """A second holder gets E-BUSY; after release the lock is free again."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "omve.lock"
            with log.RunLock(path):
                with self.assertRaises(Busy) as cm, log.RunLock(path):
                    pass
                self.assertEqual(cm.exception.code, errors.E_BUSY)
            with log.RunLock(path):
                pass


if __name__ == "__main__":
    unittest.main()
