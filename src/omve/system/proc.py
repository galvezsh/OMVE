"""Run commands: argv lists only (never a shell), logged with secrets masked, failures classified."""

import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from omve import log
from omve.errors import E_CMD_MISSING, E_CMD_TIMEOUT, CommandError, OmveError, Transient

TRANSIENT_PATTERNS = re.compile(
    "|".join(
        (
            r"could not get lock",
            r"unable to acquire the dpkg frontend lock",
            r"/var/(lib/dpkg|cache/apt/archives|lib/apt/lists)/lock",
            r"failed to remove firmware packages",
            r"invalid rpc response",
            r"none of the specified sources were found",  # salt right after a plugin install
            r"monit\.sock",
            r"socket connection broken",
            r"failed to connect .*engined",
            r"temporary failure resolving",
            r"connection timed out",
            r"could not connect to",
            r"failed to fetch",
            r"tls handshake timeout",
            r"i/o timeout",
            r"toomanyrequests",
            r"connection reset by peer",
            r"net/http: request canceled",
            r"hash sum mismatch",
        )
    ),
    re.IGNORECASE,
)
TAIL_LINES = 20


@dataclass(frozen=True)
class Result:
    """What a finished command returned."""

    argv: tuple[str, ...]
    rc: int
    out: str
    err: str


def is_transient(text: str) -> bool:
    """True when the text matches a known temporary failure."""
    return TRANSIENT_PATTERNS.search(text) is not None


def tail(text: str, lines: int = TAIL_LINES) -> str:
    """Last lines of a text."""
    return "\n".join(text.strip().splitlines()[-lines:])


def classify(result: Result) -> OmveError:
    """Error for a failed command: Transient for known temporary failures, else CommandError."""
    error = CommandError(result.argv, result.rc, tail(result.err + "\n" + result.out))
    if is_transient(result.out) or is_transient(result.err):
        return Transient(error)
    return error


def _check_argv(argv: Sequence[str]) -> tuple[str, ...]:
    """argv as a tuple of str; TypeError for a plain string or non-str items."""
    if isinstance(argv, (str, bytes)) or not isinstance(argv, (list, tuple)):
        raise TypeError("argv must be a list of str (never a shell string)")
    if not argv or not all(isinstance(a, str) for a in argv):
        raise TypeError("argv must be a non-empty list of str")
    return tuple(argv)


def _shown(argv: tuple[str, ...], secret: bool) -> str:
    """argv as written in the log: only the first two words when secret."""
    if secret:
        return " ".join(argv[:2]) + " (arguments hidden)"
    return " ".join(argv)


def _log_result(result: Result, secret: bool) -> None:
    """Log rc and (unless secret) the output."""
    if secret:
        log.write(f"  rc={result.rc} (output hidden)")
        return
    log.write(f"  rc={result.rc}")
    for name, text in (("out", result.out), ("err", result.err)):
        if text.strip():
            log.write(f"  {name}: " + text.rstrip().replace("\n", "\n    "))


def run(
    argv: Sequence[str],
    *,
    input: str | None = None,
    timeout: float = 900,
    check: bool = True,
    secret: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
    quiet: bool = False,
) -> Result:
    """Run argv (no shell), log it (not when quiet: polling), raise a classified error on rc != 0."""
    args = _check_argv(argv)
    full_env = dict(os.environ)
    full_env.update(LC_ALL="C.UTF-8", DEBIAN_FRONTEND="noninteractive")
    if env:
        full_env.update(env)
    if not quiet:
        log.write(f"RUN {_shown(args, secret)}")
    try:
        proc = subprocess.run(
            args,
            input=input,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=full_env,
            cwd=cwd,
            check=False,
        )
    except FileNotFoundError:
        raise CommandError(args, 127, "command not found", E_CMD_MISSING) from None
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else exc.stdout or ""
        raise CommandError(args, -1, "" if secret else tail(out), E_CMD_TIMEOUT) from None
    result = Result(args, proc.returncode, proc.stdout, proc.stderr)
    if not quiet:
        _log_result(result, secret)
    if check and result.rc != 0:
        if secret:  # keep the transient detection, never the arguments or the output
            error: OmveError = CommandError(args[:2], result.rc, "(output hidden)")
            raise Transient(error) if is_transient(result.out + result.err) else error
        raise classify(result)
    return result


def run_attached(argv: Sequence[str], *, cwd: str | None = None) -> int:
    """Run argv with the terminal attached (output shown live, e.g. logs -f); returns the exit code."""
    args = _check_argv(argv)
    log.write(f"RUN {_shown(args, False)} (attached)")
    try:
        return subprocess.run(args, cwd=cwd, check=False).returncode
    except FileNotFoundError:
        raise CommandError(args, 127, "command not found", E_CMD_MISSING) from None
    except KeyboardInterrupt:
        return 130
