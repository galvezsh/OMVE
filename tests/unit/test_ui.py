"""ui.py: line format, colours, prompts with --yes, typed confirmations, passwords."""

import io
import unittest
from dataclasses import dataclass

from omve import errors
from omve.errors import Aborted
from omve.redact import clear_secrets, redact
from omve.ui import Ui


class FakeTty(io.StringIO):
    """A terminal with scripted answers; records what was written."""

    def __init__(self, answers: list[str]) -> None:
        """Answers are read one per line."""
        super().__init__("".join(a + "\n" for a in answers))
        self.shown: list[str] = []

    def write(self, s: str) -> int:
        """Record prompts instead of mixing them with the input."""
        self.shown.append(s)
        return len(s)


@dataclass
class Chg:
    """Stand-in for engine.step.Change."""

    text: str
    confirm: str | None = None


def make(answers: list[str] | None = None, *, yes: bool = False, secrets: list[str] | None = None):
    """A Ui writing to a buffer, with a fake terminal (None answers = no terminal)."""
    out = io.StringIO()
    tty = FakeTty(answers) if answers is not None else None
    queue = list(secrets or [])
    ui = Ui(yes=yes, out=out, tty=lambda: tty, read_secret=lambda prompt, stream: queue.pop(0), color=False)
    return ui, out, tty


class OutputTest(unittest.TestCase):
    """Terminal lines."""

    def test_format(self) -> None:
        """Tags are aligned; title and info lines as designed."""
        ui, out, _ = make()
        ui.title("Base")
        ui.ok("a")
        ui.done("b")
        ui.plan("c")
        ui.warn("d")
        ui.fail("e")
        ui.info("f\ng")
        self.assertEqual(
            out.getvalue().splitlines(),
            [
                "== Base ==",
                "  [OK]   a",
                "  [DONE] b",
                "  [PLAN] c",
                "  [WARN] d",
                "  [FAIL] e",
                "          f",
                "          g",
            ],
        )

    def test_colour_only_when_asked(self) -> None:
        """Colour codes appear only with color=True; a StringIO is not a tty."""
        out = io.StringIO()
        Ui(out=out).ok("x")
        self.assertNotIn("\033", out.getvalue())
        out = io.StringIO()
        Ui(out=out, color=True).ok("x")
        self.assertIn("\033[32m", out.getvalue())


class AskTest(unittest.TestCase):
    """ask()."""

    def test_answers(self) -> None:
        """y/yes = True, anything else = False."""
        ui, _, _ = make(["y", "YES", "", "n", "maybe"])
        self.assertEqual([ui.ask("q?") for _ in range(5)], [True, True, False, False, False])

    def test_yes_flag(self) -> None:
        """--yes answers yes without a terminal, except when allow_yes is False."""
        ui, _, _ = make(None, yes=True)
        self.assertTrue(ui.ask("q?"))
        self.assertFalse(ui.ask("keys?", allow_yes=False))

    def test_no_terminal_is_no(self) -> None:
        """Without a terminal the answer is no."""
        ui, _, _ = make(None)
        self.assertFalse(ui.ask("q?"))


class ConfirmTest(unittest.TestCase):
    """confirm_typed()."""

    def test_typed_name(self) -> None:
        """The exact name goes on; anything else aborts."""
        ui, _, _ = make(["tank"])
        ui.confirm_typed(Chg("wipe tank", "tank"))
        ui, _, _ = make(["Tank"])
        with self.assertRaises(Aborted) as cm:
            ui.confirm_typed(Chg("wipe tank", "tank"))
        self.assertEqual(cm.exception.code, errors.E_ABORT)

    def test_never_with_yes(self) -> None:
        """--yes never answers a destructive confirmation."""
        ui, _, _ = make(["tank"], yes=True)
        with self.assertRaises(Aborted):
            ui.confirm_typed(Chg("wipe tank", "tank"))

    def test_no_terminal(self) -> None:
        """No terminal: aborted."""
        ui, _, _ = make(None)
        with self.assertRaises(Aborted):
            ui.confirm_typed(Chg("wipe tank", "tank"))

    def test_without_name_asks_yes_no(self) -> None:
        """A destructive change without a name asks y/N."""
        ui, _, _ = make(["y"])
        ui.confirm_typed(Chg("remove share"))
        ui, _, _ = make(["n"])
        with self.assertRaises(Aborted):
            ui.confirm_typed(Chg("remove share"))


class PasswordTest(unittest.TestCase):
    """ask_password()."""

    def tearDown(self) -> None:
        """Forget secrets."""
        clear_secrets()

    def test_twice_and_registered(self) -> None:
        """A mismatch asks again; the accepted password becomes a known secret."""
        ui, _, _ = make([], secrets=["abcd1", "abcd2", "", "", "Good-pass", "Good-pass"])
        self.assertEqual(ui.ask_password("sysadmin"), "Good-pass")
        self.assertEqual(redact("x Good-pass"), "x ***")

    def test_gives_up(self) -> None:
        """Three failed tries abort; no terminal aborts at once."""
        ui, _, _ = make([], secrets=["a1b2", "x"] * 3)
        with self.assertRaises(Aborted):
            ui.ask_password("sysadmin")
        ui, _, _ = make(None)
        with self.assertRaises(Aborted):
            ui.ask_password("sysadmin")


if __name__ == "__main__":
    unittest.main()
