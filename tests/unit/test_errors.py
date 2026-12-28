"""errors.py: stable codes, redaction in messages, wrapping."""

import json
import re
import unittest
from pathlib import Path

from omve import errors
from omve.errors import (
    Aborted,
    Busy,
    CommandError,
    NeedsReboot,
    OmveError,
    PreflightError,
    Problem,
    ProfileError,
    RpcError,
    Transient,
    VerifyError,
)
from omve.redact import add_secret, clear_secrets, redact

ROOT = Path(__file__).resolve().parents[2]
SPECS = ROOT / "specs" / "rebuild"


def all_codes() -> dict[str, str]:
    """Every E_* constant of errors.py."""
    return {k: v for k, v in vars(errors).items() if k.startswith("E_")}


class CodesTest(unittest.TestCase):
    """The code table."""

    def test_codes_are_unique_and_well_formed(self) -> None:
        """Each constant is E-UPPER[-UPPER] and its name matches its value."""
        codes = all_codes()
        self.assertEqual(len(set(codes.values())), len(codes))
        for name, value in codes.items():
            self.assertRegex(value, r"^E-[A-Z0-9]+(-[A-Z0-9]+)*$")
            self.assertEqual(name, value.replace("-", "_"))

    def test_every_code_in_the_design_exists(self) -> None:
        """Codes named in specs/rebuild are all defined (design and code stay in sync)."""
        text = "\n".join(p.read_text() for p in SPECS.rglob("*.md"))
        named = set(re.findall(r"\bE-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", text))
        named.discard("E-PROFILE-")  # "E-PROFILE-*" family placeholder
        named.discard("E-PREFLIGHT-DOCKERUSB")  # removed in 0.20; still named in the change history
        self.assertEqual(named - set(all_codes().values()), set())

    def test_every_code_in_readme(self) -> None:
        """README's "Error codes" table names every code (families as E-X (-A, -B))."""
        table = (ROOT / "README.md").read_text().split("## Error codes", 1)[1].split("\n## ", 1)[0]
        for family, members in re.findall(r"(E-[A-Z]+) \(([^)]*)\)", table):
            table += " " + " ".join(family + m.strip() for m in members.split(","))
        for code in all_codes().values():
            self.assertRegex(table, rf"{code}(?![A-Z0-9-])", code)


class ErrorsTest(unittest.TestCase):
    """The error classes."""

    def tearDown(self) -> None:
        """Forget secrets added by a test."""
        clear_secrets()

    def test_message_is_redacted(self) -> None:
        """A known secret never appears in an error."""
        add_secret("hunter22")
        e = OmveError(errors.E_CMD, "password hunter22 refused")
        self.assertNotIn("hunter22", str(e))
        self.assertNotIn("hunter22", e.message)

    def test_command_error_redacts_argv_and_tail(self) -> None:
        """CommandError masks secrets in argv and output."""
        add_secret("s3cret!")
        e = CommandError(["tool", "--pass=s3cret!"], 2, "bad s3cret!")
        self.assertEqual(e.code, errors.E_CMD)
        self.assertEqual(e.rc, 2)
        self.assertNotIn("s3cret!", " ".join(e.argv) + e.tail + str(e))

    def test_transient_keeps_original_code(self) -> None:
        """Transient wraps and carries the code of the original error."""
        e = Transient(RpcError("Config", "applyChanges", "monit.sock"))
        self.assertEqual(e.code, errors.E_RPC)
        self.assertIsInstance(e.original, RpcError)

    def test_codes_of_each_class(self) -> None:
        """Each class has its fixed code."""
        p = Problem("server.yaml", "admin.user", errors.E_PROFILE_VALUE, "bad")
        self.assertEqual(ProfileError([p]).code, errors.E_PROFILE)
        self.assertEqual(ProfileError([p]).problems, [p])
        self.assertEqual(PreflightError([p]).code, errors.E_PREFLIGHT)
        self.assertEqual(VerifyError("base.x", "still").code, errors.E_VERIFY)
        self.assertEqual(Busy(["apt"]).code, errors.E_BUSY)
        self.assertEqual(Busy(["apt"]).reasons, ["apt"])
        self.assertEqual(Aborted("no").code, errors.E_ABORT)

    def test_needs_reboot_is_not_an_omve_error(self) -> None:
        """NeedsReboot is a signal, not an error."""
        self.assertFalse(issubclass(NeedsReboot, OmveError))
        self.assertEqual(NeedsReboot("kernel").reason, "kernel")


class RedactTest(unittest.TestCase):
    """redact()."""

    def tearDown(self) -> None:
        """Forget secrets added by a test."""
        clear_secrets()

    def test_explicit_set(self) -> None:
        """Values of len >= 4 are masked; shorter ones are left (too many false hits)."""
        self.assertEqual(redact("a abc abcd", {"abc", "abcd"}), "a abc ***")

    def test_longest_first(self) -> None:
        """A secret containing another is masked whole."""
        self.assertEqual(redact("pass1234", {"pass", "pass1234"}), "***")

    def test_registry(self) -> None:
        """add_secret feeds the default set; short and empty values are ignored."""
        add_secret("topsecret")
        add_secret("ab")
        add_secret(None)
        self.assertEqual(redact("x topsecret ab"), "x *** ab")

    def test_json_form(self) -> None:
        """A secret with quotes or accents is masked as JSON writes it too."""
        add_secret('una "frase" con ñ')
        for ascii_only in (True, False):
            line = json.dumps({"passphrase": 'una "frase" con ñ'}, ensure_ascii=ascii_only)
            self.assertEqual(redact(line), '{"passphrase": "***"}')


if __name__ == "__main__":
    unittest.main()
