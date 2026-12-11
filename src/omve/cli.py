"""Command line: check | plan | apply | status | profile | version. Only place that catches every error."""

import argparse
import sys
import traceback
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import TextIO

import yaml

from omve import VERSION, apps_cmd, log
from omve.blocks import BLOCKS, NAMES
from omve.engine import state as statefile
from omve.engine.runner import EXIT_ABORTED, EXIT_ERROR, EXIT_OK, EXIT_REBOOT, EXIT_USAGE, PREFLIGHT, Runner
from omve.engine.state import State
from omve.engine.step import Ctx, Flags
from omve.errors import (
    E_PREFLIGHT_ROOT,
    E_PROFILE_MISSING,
    Aborted,
    OmveError,
    PreflightError,
    Problem,
    ProfileError,
)
from omve.profile import model
from omve.profile.validate import load_profile
from omve.system import Sys, host
from omve.system.idle import Idle
from omve.ui import Ui


def parser() -> argparse.ArgumentParser:
    """The argument parser."""
    p = argparse.ArgumentParser(
        prog="omve", description="Turns OpenMediaVault 8 into the server of a profile."
    )
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def profile_arg(cmd: argparse.ArgumentParser) -> None:
        """--profile DIR (default: the one remembered by the last apply)."""
        cmd.add_argument("--profile", type=Path, metavar="DIR", help="profile folder (default: last used)")

    def usb_arg(cmd: argparse.ArgumentParser) -> None:
        """--allow-usb-system-disk (this run only; never in the profile, never implied by --yes)."""
        cmd.add_argument(
            "--allow-usb-system-disk", action="store_true", help="accept a USB system disk (not advised)"
        )

    check = sub.add_parser("check", help="preflight checks only; changes nothing")
    profile_arg(check)
    usb_arg(check)
    plan = sub.add_parser("plan", help="list every change apply would make; changes nothing")
    profile_arg(plan)
    usb_arg(plan)
    plan.add_argument("--only", choices=NAMES, metavar="BLOCK", help="one block: " + ", ".join(NAMES))
    apply = sub.add_parser("apply", help="make the server match the profile")
    profile_arg(apply)
    usb_arg(apply)
    apply.add_argument("--only", choices=NAMES, metavar="BLOCK", help="one block (earlier ones must be done)")
    apply.add_argument("--yes", action="store_true", help="answer yes (never to typed confirmations)")
    apply.add_argument("--reboot", action="store_true", help="reboot by itself when needed")
    apply.add_argument(
        "--confirm-ssh-keys", action="store_true", help="key login was tested: close passwords"
    )
    sub.add_parser("status", help="state of the last runs; changes nothing")
    night = sub.add_parser("nightly", help="the nightly job (run by omve-nightly.timer)")
    night.add_argument("action", choices=("run", "status", "_create"), help="run | status")
    night.add_argument("archive", nargs="?", help=argparse.SUPPRESS)
    bk = sub.add_parser("backup", help="start the nightly job now and show how it went")
    bk.add_argument("action", choices=("now",), help="now")
    apps = sub.add_parser("apps", help="list, start, stop, restart, show logs of or update the apps")
    profile_arg(apps)
    apps.add_argument("action", choices=apps_cmd.ACTIONS, help=" | ".join(apps_cmd.ACTIONS))
    apps.add_argument("app", nargs="?", help="app name (all actions but list)")
    apps.add_argument("-f", "--follow", action="store_true", help="logs: keep following")
    profile_arg(sub.add_parser("profile", help="print the effective profile (secrets as ***)"))
    sub.add_parser("version", help="print the version")
    return p


def now() -> str:
    """Local time, ISO format."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def print_problems(ui: Ui, problems: Sequence[Problem]) -> None:
    """One [FAIL] line per problem: file: key: CODE: text."""
    for p in problems:
        where = ": ".join(x for x in (p.file, p.key) if x)
        ui.fail(f"{where}: {p.code}: {p.text}")


class App:
    """One invocation: parsed args, ui, root flag, state."""

    def __init__(self, args: argparse.Namespace, out: TextIO) -> None:
        """Keep args; build the ui."""
        self.args = args
        self.root = host.is_root()
        self.ui = Ui(yes=getattr(args, "yes", False), out=out)

    def state(self, writable: bool) -> State:
        """State from /var/lib/omve (root); a memory copy unless writable; fresh on the laptop."""
        if not self.root:
            return State()
        loaded = State.load(statefile.DEFAULT_PATH)
        return loaded if writable else State(None, loaded.data)

    def profile(self, state: State) -> model.Profile:
        """Load the profile from --profile or the remembered one; warnings shown."""
        path = self.args.profile or state.data.get("profile")
        if not path:
            raise ProfileError(
                [Problem("", "--profile", E_PROFILE_MISSING, "no profile given and none remembered")]
            )
        profile = load_profile(Path(path))
        for warning in profile.warnings:
            self.ui.warn(warning)
        return profile

    def ctx(self, profile: model.Profile, state: State, flags: Flags) -> Ctx:
        """Context for the runner with the real system adapters."""
        return Ctx(
            profile=profile,
            sys=Sys(idle=Idle(notify=self.ui.info)),
            ui=self.ui,
            state=state,
            flags=flags,
            root=self.root,
        )

    def plan_flags(self) -> Flags:
        """Flags of check and plan (nothing changes)."""
        return Flags(plan=True, allow_usb_system_disk=self.args.allow_usb_system_disk)

    # --- commands -----------------------------------------------------------------------------
    def check(self) -> int:
        """Preflight only, in plan mode."""
        state = self.state(writable=False)
        ctx = self.ctx(self.profile(state), state, self.plan_flags())
        Runner(ctx).run([b for b in BLOCKS if b.name == PREFLIGHT])
        return EXIT_OK

    def plan(self) -> int:
        """Every [PLAN] line; nothing changes."""
        state = self.state(writable=False)
        ctx = self.ctx(self.profile(state), state, self.plan_flags())
        out = Runner(ctx).run(BLOCKS, self.args.only)
        if self.root:
            self.ui.info(f"{out.planned} change(s) planned")
        else:
            self.ui.info("profile is valid; the server was not checked (not root)")
        return EXIT_OK

    def apply(self) -> int:
        """Run the blocks; state, lock, journal entry."""
        if not self.root:
            raise OmveError(E_PREFLIGHT_ROOT, "apply must run as root", "sudo omve apply ...")
        with log.RunLock():
            state = self.state(writable=True)
            profile = self.profile(state)
            a = self.args
            flags = Flags(
                yes=a.yes,
                reboot=a.reboot,
                confirm_ssh_keys=a.confirm_ssh_keys,
                allow_usb_system_disk=a.allow_usb_system_disk,
            )
            command = "apply" + (f" --only {a.only}" if a.only else "")
            host.journal_event(
                "omve_run", "omve", {"cmd": command, "version": VERSION}, f"omve {VERSION} {command}"
            )
            state.start_run(command, profile.root, VERSION, now())
            result = "error"
            try:
                out = Runner(self.ctx(profile, state, flags)).run(BLOCKS, a.only)
                result = "reboot" if out.exit_code == EXIT_REBOOT else "ok"
                self.ui.info(f"{out.changes} change(s) made")
                return out.exit_code
            except Aborted:
                result = "aborted"
                raise
            except KeyboardInterrupt:
                result = "interrupted"
                raise
            finally:
                state.end_run(result, now())

    def status(self) -> int:
        """State and main live facts; changes nothing."""
        self.ui.title(f"OMVE {VERSION}")
        if not self.root:
            self.ui.info("skipped (not root)")
            return EXIT_OK
        data = State.load(statefile.DEFAULT_PATH).data
        self.ui.info(f"profile: {data.get('profile') or '-'}")
        self.ui.info(f"blocks done: {', '.join(data.get('blocks_done') or []) or '-'}")
        pending = data.get("reboot_pending")
        if pending:
            same = pending.get("boot_id") == host.boot_id()
            self.ui.warn(f"reboot {'needed' if same else 'done'}: {pending.get('reason')}")
        run = data.get("last_run") or {}
        if run:
            self.ui.info(
                f"last run: {run.get('command')} {run.get('start')} -> {run.get('result')}"
                f" ({run.get('changes', 0)} change(s))"
            )
        self.map_status()
        return EXIT_OK

    def map_status(self) -> None:
        """The storage map checked live: one line per path, then the last good copies."""
        import json
        from pathlib import Path

        from omve import storage_map
        from omve.nightly import STATUS
        from omve.system import disks, files

        self.ui.title("Storage map")
        try:
            doc = json.loads(files.read_text(storage_map.EXPECTED) or "null")
        except ValueError:
            doc = None
        if not doc:
            self.ui.info(f"no {storage_map.EXPECTED}: run omve apply")
            return
        rows = storage_map.verify(doc, disks.place_of, disks.system_disk())
        try:
            night = json.loads(files.read_text(STATUS) or "{}")
        except ValueError:
            night = {}
        img = next((r["path"] for r in rows if r["id"] == "system-image"), "")
        names = [f.name for f in Path(img).glob("backup-omv-*")] if img else []
        show = {"ok": self.ui.ok, "wrong": self.ui.warn}
        for state, text in storage_map.status_lines(doc, rows, night, storage_map.image_time(names)):
            show.get(state, self.ui.info)(text)

    def nightly(self) -> int:
        """omve nightly run|status (root)."""
        if not self.root:
            self.ui.fail("omve nightly needs root")
            return EXIT_USAGE
        from omve import nightly

        return nightly.main(self.args.action, self.args.archive)

    def backup(self) -> int:
        """omve backup now: start the service, show this run's journal lines and the result."""
        if not self.root:
            self.ui.fail("omve backup needs root (sudo omve backup now)")
            return EXIT_USAGE
        from omve import nightly
        from omve.system import proc

        since = proc.run(["date", "+%Y-%m-%d %H:%M:%S"], quiet=True).out.strip()
        self.ui.info("nightly job running (this can take long the first time)...")
        rc = proc.run(["systemctl", "start", "omve-nightly.service"], check=False, timeout=86400).rc
        log_lines = proc.run(
            ["journalctl", "-u", "omve-nightly.service", "--since", since, "-o", "cat", "--no-pager"],
            check=False,
            quiet=True,
        ).out
        print(log_lines.rstrip(), file=self.ui.out)
        st = nightly.nightly_ops.read_json(nightly.STATUS)
        b, p = st.get("backup", {}), st.get("parity", {})
        parts = [
            f"backup {b.get('result', '-')}" if b.get("enabled") else "",
            f"parity {p.get('result', '-')}" if p.get("enabled") else "",
        ]
        line = ", ".join(x for x in parts if x) or "nothing to do"
        bad = rc != 0 or b.get("result") == "failed" or p.get("result") == "failed"
        (self.ui.fail if bad else self.ui.done)(line)
        return EXIT_ERROR if bad else EXIT_OK

    def apps(self) -> int:
        """omve apps ACTION [APP]: needs root (Docker)."""
        if not self.root:
            self.ui.fail("omve apps needs root (sudo omve apps ...)")
            return EXIT_USAGE
        profile = self.profile(self.state(writable=False))
        a = self.args
        return apps_cmd.run(profile, Sys(), self.ui, a.action, a.app, a.follow)

    def profile_cmd(self) -> int:
        """Print the effective profile."""
        profile = self.profile(self.state(writable=False))
        text = yaml.safe_dump(model.effective(profile), sort_keys=False, allow_unicode=True)
        print(text, end="", file=self.ui.out)
        return EXIT_OK


def run(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    """Parse argv, run the command, map errors to exit codes."""
    args = parser().parse_args(argv)
    if args.command == "version":
        print(VERSION, file=out or sys.stdout)
        return EXIT_OK
    app = App(args, out or sys.stdout)
    if app.root and args.command in ("apply", "check", "plan", "status", "profile", "apps"):
        log.setup()
        log.write(f"==== omve {VERSION} {' '.join(argv if argv is not None else sys.argv[1:])} ====")
    handler = {
        "check": app.check,
        "plan": app.plan,
        "apply": app.apply,
        "status": app.status,
        "profile": app.profile_cmd,
        "apps": app.apps,
        "nightly": app.nightly,
        "backup": app.backup,
    }[args.command]
    try:
        return handler()
    except ProfileError as exc:
        app.ui.fail("the profile has problems:")
        print_problems(app.ui, exc.problems)
        return EXIT_USAGE
    except PreflightError as exc:
        print_problems(app.ui, exc.failed)
        return EXIT_ERROR
    except Aborted as exc:
        app.ui.fail(f"{exc.code}: {exc.message}")
        return EXIT_ABORTED
    except OmveError as exc:
        app.ui.fail(f"{exc.code}: {exc.message}")
        if exc.hint:
            app.ui.info(exc.hint)
        tail = getattr(exc, "tail", "") or getattr(getattr(exc, "original", None), "tail", "")
        if tail:
            app.ui.info(tail)
        return EXIT_ERROR
    except KeyboardInterrupt:
        app.ui.fail("interrupted: run the same command again to continue")
        return EXIT_ABORTED
    except Exception:  # the one catch-all: log the traceback
        log.write(traceback.format_exc())
        app.ui.fail(
            "internal error (details in /var/log/omve/omve.log)" if app.root else traceback.format_exc()
        )
        return EXIT_ERROR
    finally:
        log.close()


def main() -> None:
    """Entry point: exit with run()'s code."""
    sys.exit(run())
