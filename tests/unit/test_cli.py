"""cli: commands on the laptop (not root), exit codes, profile printing without secrets (AC3, AC4)."""

import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from omve import VERSION, errors
from omve.cli import run
from omve.engine.runner import EXIT_ERROR, EXIT_OK, EXIT_USAGE
from omve.redact import clear_secrets

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "profiles"


class CliTest(unittest.TestCase):
    """Commands as a normal user (as on the laptop)."""

    def setUp(self) -> None:
        """A safe copy of the l1 fixture; root forced off."""
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "l1"
        shutil.copytree(FIXTURES / "l1", self.path)
        for p in [self.path, *self.path.rglob("*")]:
            os.chmod(p, 0o700 if p.is_dir() else 0o644)
        os.chmod(self.path / "secrets.env", 0o600)
        patcher = mock.patch("omve.system.host.is_root", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        """Clean up."""
        self.tmp.cleanup()
        clear_secrets()

    def omve(self, *argv: str) -> tuple[int, str]:
        """Exit code and output."""
        out = io.StringIO()
        return run(list(argv), out), out.getvalue()

    def test_version(self) -> None:
        """version prints VERSION."""
        self.assertEqual(self.omve("version"), (EXIT_OK, VERSION + "\n"))

    def test_plan_not_root(self) -> None:
        """plan validates the profile and skips every root block (the T1.5 check)."""
        rc, out = self.omve("plan", "--profile", str(self.path))
        self.assertEqual(rc, EXIT_OK)
        self.assertEqual(out.count("skipped (not root)"), 10)  # every block but preflight
        self.assertIn("== Preflight ==", out)

    def test_check_and_only(self) -> None:
        """check runs only preflight; plan --only runs preflight + that block."""
        rc, out = self.omve("check", "--profile", str(self.path))
        self.assertEqual((rc, out.count("== ")), (EXIT_OK, 1))
        rc, out = self.omve("plan", "--profile", str(self.path), "--only", "storage")
        self.assertEqual((rc, out.count("== ")), (EXIT_OK, 2))

    def test_profile_prints_effective_without_secrets(self) -> None:
        """profile prints defaults and *** for secrets; no secret value appears."""
        rc, out = self.omve("profile", "--profile", str(self.path))
        self.assertEqual(rc, EXIT_OK)
        self.assertIn("spindown_minutes: 20", out)
        self.assertIn("BACKUP_PASSPHRASE: '***'", out)
        for secret in ("correct horse", "web-pass-12345", "mail-app-password"):
            self.assertNotIn(secret, out)

    def test_bad_profile_exit_2_with_codes(self) -> None:
        """A bad profile: exit 2, every problem with its code."""
        os.chmod(self.path / "secrets.env", 0o644)
        rc, out = self.omve("plan", "--profile", str(self.path))
        self.assertEqual(rc, EXIT_USAGE)
        self.assertIn(errors.E_PROFILE_PERM, out)

    def test_no_profile(self) -> None:
        """No --profile and none remembered: exit 2."""
        rc, out = self.omve("plan")
        self.assertEqual(rc, EXIT_USAGE)
        self.assertIn(errors.E_PROFILE_MISSING, out)

    def test_apply_needs_root(self) -> None:
        """apply as a normal user: E-PREFLIGHT-ROOT, exit 1, nothing done."""
        rc, out = self.omve("apply", "--profile", str(self.path), "--yes")
        self.assertEqual(rc, EXIT_ERROR)
        self.assertIn(errors.E_PREFLIGHT_ROOT, out)

    def test_allow_usb_system_disk_flag(self) -> None:
        """check, plan and apply take --allow-usb-system-disk; other commands do not."""
        from omve.cli import parser

        for cmd in ("check", "plan", "apply"):
            self.assertTrue(parser().parse_args([cmd, "--allow-usb-system-disk"]).allow_usb_system_disk)
            self.assertFalse(parser().parse_args([cmd]).allow_usb_system_disk)
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            parser().parse_args(["status", "--allow-usb-system-disk"])

    def test_usage(self) -> None:
        """Unknown block or command: argparse exits 2."""
        with self.assertRaises(SystemExit) as cm, mock.patch("sys.stderr", io.StringIO()):
            run(["plan", "--only", "nope"])
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
