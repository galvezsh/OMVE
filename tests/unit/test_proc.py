"""system/proc.py: argv only, env, logging with secrets hidden, classification."""

import tempfile
import unittest
from pathlib import Path

from omve import errors, log
from omve.errors import CommandError, Transient
from omve.redact import add_secret, clear_secrets
from omve.system import proc


class LoggedTest(unittest.TestCase):
    """Base: a temporary log file for each test."""

    def setUp(self) -> None:
        """Open a log in a temp dir."""
        self.tmp = tempfile.TemporaryDirectory()
        self.logfile = Path(self.tmp.name) / "log" / "omve.log"
        log.setup(self.logfile)

    def tearDown(self) -> None:
        """Close the log, forget secrets."""
        log.close()
        clear_secrets()
        self.tmp.cleanup()

    def logged(self) -> str:
        """Everything written to the log."""
        return self.logfile.read_text()


class RunTest(LoggedTest):
    """proc.run()."""

    def test_ok(self) -> None:
        """Output is captured; RUN line is logged."""
        r = proc.run(["echo", "hello"])
        self.assertEqual((r.rc, r.out, r.argv), (0, "hello\n", ("echo", "hello")))
        self.assertIn("RUN echo hello", self.logged())

    def test_string_argv_refused(self) -> None:
        """A shell string is a TypeError, and so are non-str items and an empty list."""
        for bad in ("echo hi", b"echo", ["echo", 1], [], None):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                proc.run(bad)  # type: ignore[arg-type]

    def test_env(self) -> None:
        """LC_ALL and DEBIAN_FRONTEND are set; extra env is merged."""
        r = proc.run(["sh", "-c", 'echo "$LC_ALL $DEBIAN_FRONTEND $X"'], env={"X": "y"})
        self.assertEqual(r.out, "C.UTF-8 noninteractive y\n")

    def test_input_and_cwd(self) -> None:
        """Input goes to stdin; cwd is used."""
        self.assertEqual(proc.run(["cat"], input="abc").out, "abc")
        self.assertEqual(proc.run(["pwd"], cwd=self.tmp.name).out.strip(), str(Path(self.tmp.name).resolve()))

    def test_failure_is_command_error(self) -> None:
        """rc != 0 raises CommandError with rc and output tail."""
        with self.assertRaises(CommandError) as cm:
            proc.run(["sh", "-c", "echo boom >&2; exit 3"])
        self.assertEqual((cm.exception.code, cm.exception.rc), (errors.E_CMD, 3))
        self.assertIn("boom", cm.exception.tail)

    def test_no_check(self) -> None:
        """check=False returns the failed result."""
        self.assertEqual(proc.run(["false"], check=False).rc, 1)

    def test_transient(self) -> None:
        """Known temporary failures raise Transient carrying E-CMD."""
        with self.assertRaises(Transient) as cm:
            proc.run(["sh", "-c", "echo 'E: Could not get lock /var/lib/dpkg/lock-frontend' >&2; exit 100"])
        self.assertEqual(cm.exception.code, errors.E_CMD)

    def test_missing_command(self) -> None:
        """A missing program is E-CMD-MISSING."""
        with self.assertRaises(CommandError) as cm:
            proc.run(["/nonexistent/omve-nothing"])
        self.assertEqual(cm.exception.code, errors.E_CMD_MISSING)

    def test_timeout(self) -> None:
        """A command over its timeout is E-CMD-TIMEOUT."""
        with self.assertRaises(CommandError) as cm:
            proc.run(["sleep", "5"], timeout=0.2)
        self.assertEqual(cm.exception.code, errors.E_CMD_TIMEOUT)

    def test_secret_hides_arguments_input_and_output(self) -> None:
        """secret=True logs only argv[0:2]; input and output never reach the log or the error."""
        r = proc.run(["sh", "-c", "cat; echo leaked-out"], input="pw-in-stdin", secret=True)
        self.assertIn("leaked-out", r.out)
        text = self.logged()
        self.assertIn("RUN sh -c (arguments hidden)", text)
        for leak in ("cat;", "pw-in-stdin", "leaked-out"):
            self.assertNotIn(leak, text)
        with self.assertRaises(CommandError) as cm:
            proc.run(["sh", "-c", "echo topsecret-arg; exit 1", "topsecret-arg"], secret=True)
        self.assertNotIn("topsecret-arg", str(cm.exception) + cm.exception.tail + " ".join(cm.exception.argv))
        self.assertNotIn("topsecret-arg", self.logged())

    def test_secret_failure_still_transient(self) -> None:
        """A secret command's temporary failure is still classified Transient."""
        with self.assertRaises(Transient):
            proc.run(["sh", "-c", "echo 'Temporary failure resolving x' >&2; exit 1"], secret=True)

    def test_known_secrets_redacted_in_log(self) -> None:
        """Registered secrets are masked in RUN lines and outputs."""
        add_secret("Very$ecret")
        proc.run(["echo", "Very$ecret"])
        self.assertNotIn("Very$ecret", self.logged())
        self.assertIn("***", self.logged())


class ClassifyTest(unittest.TestCase):
    """classify() and the transient patterns."""

    def test_patterns(self) -> None:
        """Every documented temporary failure matches; an ordinary error does not."""
        for text in (
            "E: Could not get lock /var/lib/dpkg/lock-frontend",
            "Unable to acquire the dpkg frontend lock",
            "open /var/lib/apt/lists/lock",
            "Failed to remove firmware packages",
            "Invalid RPC response",
            "Unable to manage file: none of the specified sources were found",
            "cannot connect to /run/monit.sock",
            "Socket connection broken",
            "Failed to connect to socket /run/omv-engined.sock",
            "Temporary failure resolving 'deb.debian.org'",
            "Connection timed out",
            "Could not connect to deb.debian.org:80",
            "W: Failed to fetch http://x/InRelease",
            "Hash Sum mismatch",
        ):
            with self.subTest(text=text):
                self.assertIsInstance(proc.classify(proc.Result(("x",), 1, "", text)), Transient)
        self.assertNotIsInstance(proc.classify(proc.Result(("x",), 1, "No such package", "")), Transient)

    def test_tail(self) -> None:
        """tail() keeps the last lines."""
        self.assertEqual(proc.tail("\n".join(map(str, range(30))), 2), "28\n29")


if __name__ == "__main__":
    unittest.main()
