"""Terminal output ([OK] [DONE] [PLAN] [WARN] [FAIL] lines, English) and prompts on /dev/tty."""

import getpass
import sys
from collections.abc import Callable
from typing import Protocol, TextIO

from omve import log
from omve.errors import Aborted
from omve.redact import add_secret

COLORS = {"OK": "32", "DONE": "36", "PLAN": "33", "WARN": "33", "FAIL": "31"}
PASSWORD_TRIES = 3


class Confirmable(Protocol):
    """What confirm_typed needs from a change (engine.step.Change)."""

    text: str
    confirm: str | None


class _Tty:
    """The terminal as two text streams: "r+" on /dev/tty fails in Python 3.13 (not seekable)."""

    def __init__(self) -> None:
        """Open /dev/tty for reading and for writing (kept open for the run)."""
        self.r = open("/dev/tty", encoding="utf-8")  # noqa: SIM115
        self.w = open("/dev/tty", "w", encoding="utf-8")  # noqa: SIM115

    def write(self, text: str) -> int:
        """Write to the terminal."""
        return self.w.write(text)

    def flush(self) -> None:
        """Flush what was written."""
        self.w.flush()

    def readline(self) -> str:
        """Read one line typed on the terminal."""
        return self.r.readline()


def _open_tty() -> TextIO | None:
    """The controlling terminal, or None when there is none (cron, systemd, ssh without -t)."""
    try:
        return _Tty()  # type: ignore[return-value]
    except OSError:
        return None


class Ui:
    """Writes the run's lines to the terminal and the log, and asks the user on the terminal."""

    def __init__(
        self,
        *,
        yes: bool = False,
        out: TextIO | None = None,
        tty: Callable[[], TextIO | None] = _open_tty,
        read_secret: Callable[[str, TextIO], str] | None = None,
        color: bool | None = None,
    ) -> None:
        """Set --yes, the output stream, how to reach the terminal and whether to colour."""
        self.yes = yes
        self.out = out if out is not None else sys.stdout
        self._tty_factory = tty
        self._tty: TextIO | None = None
        self._tty_opened = False
        self._read_secret = read_secret or (lambda prompt, stream: getpass.getpass(prompt, stream))
        self.color = self.out.isatty() if color is None else color

    # --- output -------------------------------------------------------------------------------
    def _emit(self, line: str, plain: str | None = None) -> None:
        """Print a line and log its plain form."""
        print(line, file=self.out, flush=True)
        log.write(plain if plain is not None else line)

    def _tagged(self, tag: str, text: str) -> None:
        """Print '  [TAG] text', the tag coloured on a terminal."""
        label = f"[{tag}]".ljust(6)
        plain = f"  {label} {text}"
        shown = f"  \033[{COLORS[tag]}m{label}\033[0m {text}" if self.color else plain
        self._emit(shown, plain)

    def title(self, text: str) -> None:
        """Print a block title: == text ==."""
        self._emit(f"== {text} ==")

    def ok(self, text: str) -> None:
        """Already as wanted."""
        self._tagged("OK", text)

    def done(self, text: str) -> None:
        """Changed now."""
        self._tagged("DONE", text)

    def plan(self, text: str) -> None:
        """Would change (plan mode)."""
        self._tagged("PLAN", text)

    def warn(self, text: str) -> None:
        """Something to look at; the run goes on."""
        self._tagged("WARN", text)

    def fail(self, text: str) -> None:
        """Failed."""
        self._tagged("FAIL", text)

    def info(self, text: str) -> None:
        """Extra detail under the previous line."""
        for line in text.splitlines() or [""]:
            self._emit(" " * 10 + line)

    # --- prompts ------------------------------------------------------------------------------
    def _terminal(self) -> TextIO | None:
        """The terminal for prompts (opened once), or None."""
        if not self._tty_opened:
            self._tty = self._tty_factory()
            self._tty_opened = True
        return self._tty

    def _prompt(self, tty: TextIO, question: str) -> str:
        """Write a question on the terminal and read one answer line."""
        tty.write(question)
        tty.flush()
        return tty.readline().strip()

    def ask(self, question: str, *, allow_yes: bool = True) -> bool:
        """Ask a yes/no question ([y/N]); --yes answers yes unless allow_yes is False; no terminal = no."""
        if self.yes and allow_yes:
            log.write(f"ASK {question} -> yes (--yes)")
            return True
        tty = self._terminal()
        if tty is None:
            log.write(f"ASK {question} -> no (no terminal)")
            return False
        answer = self._prompt(tty, f"{question} [y/N] ").lower() in ("y", "yes")
        log.write(f"ASK {question} -> {'yes' if answer else 'no'}")
        return answer

    def ask_password(self, label: str) -> str:
        """Ask a password twice, hidden; it is masked in every log from now on."""
        tty = self._terminal()
        if tty is None:
            raise Aborted(f"no terminal to ask the password for {label}")
        for _ in range(PASSWORD_TRIES):
            first = self._read_secret(f"Password for {label}: ", tty)
            second = self._read_secret(f"Repeat the password for {label}: ", tty)
            if first and first == second:
                add_secret(first)
                log.write(f"ASK password for {label} -> given")
                return first
            tty.write("The passwords are empty or do not match. Try again.\n")
        raise Aborted(f"no matching password for {label}")

    def confirm_typed(self, change: Confirmable) -> None:
        """Confirm a destructive change by typing its name on the terminal; never answered by --yes."""
        if self.yes:
            raise Aborted(f"destructive change needs a typed confirmation, not --yes: {change.text}")
        tty = self._terminal()
        if tty is None:
            raise Aborted(f"no terminal to confirm a destructive change: {change.text}")
        self.warn(f"DESTRUCTIVE: {change.text}")
        if change.confirm is None:
            if not self.ask("Go on?", allow_yes=False):
                raise Aborted(f"not confirmed: {change.text}")
            return
        typed = self._prompt(tty, f"Type {change.confirm} to go on: ")
        if typed != change.confirm:
            log.write(f"CONFIRM {change.confirm} -> wrong answer")
            raise Aborted(f"confirmation did not match: {change.text}")
        log.write(f"CONFIRM {change.confirm} -> typed")
