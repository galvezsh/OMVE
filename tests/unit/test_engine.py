"""engine: runner (check/plan/apply/verify, retries, reboot, order), retry, state."""

import io
import json
import stat
import tempfile
import unittest
from pathlib import Path

from omve import errors
from omve.engine.retry import retry
from omve.engine.runner import EXIT_OK, EXIT_REBOOT, Runner, select
from omve.engine.state import State
from omve.engine.step import Block, Change, Ctx, Flags, Step
from omve.errors import Aborted, CommandError, NeedsReboot, OmveError, Transient, VerifyError
from omve.ui import Ui
from tests.fake import FakeClock, FakeSys


class Thing:
    """A tiny desired-state target: value wanted vs value present, with scripted apply failures."""

    def __init__(self, name: str, present: str = "old", wanted: str = "new", **kw) -> None:
        """failures: errors raised by the first applies; stuck: apply does nothing."""
        self.name, self.present, self.wanted = name, present, wanted
        self.failures: list[BaseException] = list(kw.get("failures", []))
        self.stuck = kw.get("stuck", False)
        self.applies = 0

    def step(self, **kw) -> Step:
        """A Step for this thing."""
        return Step(id=f"t.{self.name}", title=f"thing {self.name}", check=self.check, apply=self.apply, **kw)

    def check(self, ctx: Ctx) -> Change | None:
        """Change when present differs from wanted."""
        return None if self.present == self.wanted else Change(f"set {self.name} to {self.wanted}")

    def apply(self, ctx: Ctx) -> None:
        """Make it so, unless a scripted failure comes first."""
        self.applies += 1
        ctx.sys.calls.append(f"apply {self.name}")
        if self.failures:
            raise self.failures.pop(0)
        if not self.stuck:
            self.present = self.wanted


def transient() -> Transient:
    """A temporary failure."""
    return Transient(CommandError(["apt-get"], 100, "Could not get lock"))


def block(name: str, *steps: Step, enabled: bool = True) -> Block:
    """A block with fixed steps."""
    return Block(name, name.title(), lambda ctx: list(steps), lambda ctx: enabled)


class Base(unittest.TestCase):
    """Context with FakeSys, memory state, buffered ui, fake clock."""

    def make(self, **flags) -> Ctx:
        """A fresh context."""
        self.out = io.StringIO()
        self.sys = FakeSys()
        self.clock = FakeClock()
        ui = Ui(yes=flags.get("yes", False), out=self.out, tty=lambda: None, color=False)
        self.ctx = Ctx(profile=None, sys=self.sys, ui=ui, state=State(), flags=Flags(**flags))
        return self.ctx

    def runner(self) -> Runner:
        """A runner with the fake clock."""
        return Runner(self.ctx, sleep=self.clock.sleep)

    def lines(self) -> list[str]:
        """Printed lines."""
        return self.out.getvalue().splitlines()


class RunnerTest(Base):
    """The main loop."""

    def test_apply_then_rerun_no_changes(self) -> None:
        """First run changes and marks blocks done; second run only [OK] (AC5)."""
        self.make()
        a, b = Thing("a"), Thing("b", present="new")
        blocks = [block("base", a.step(), b.step())]
        out = self.runner().run(blocks)
        self.assertEqual((out.changes, out.exit_code), (1, EXIT_OK))
        self.assertEqual(self.lines(), ["== Base ==", "  [DONE] set a to new", "  [OK]   thing b"])
        self.assertEqual(self.sys.calls, ["idle.wait_idle", "apply a"])
        self.assertEqual(self.ctx.state.blocks_done, ["base"])
        self.make()
        out = self.runner().run(blocks)
        self.assertEqual(out.changes, 0)
        self.assertEqual(self.sys.calls, [])

    def test_plan_changes_nothing(self) -> None:
        """Plan prints [PLAN] lines, applies nothing, marks nothing done (AC4)."""
        self.make(plan=True)
        a = Thing("a")
        out = self.runner().run([block("base", a.step())])
        self.assertEqual((out.planned, out.changes, a.applies), (1, 0, 0))
        self.assertIn("  [PLAN] set a to new", self.lines())
        self.assertEqual(self.ctx.state.blocks_done, [])
        self.assertEqual(self.sys.calls, [])

    def test_no_idle_wait_when_not_needed(self) -> None:
        """idle=False skips wait_idle."""
        self.make()
        self.runner().run([block("base", Thing("a").step(idle=False))])
        self.assertEqual(self.sys.calls, ["apply a"])

    def test_transient_retried_with_backoff(self) -> None:
        """Transient errors are retried, waiting for idle before each try (AC6)."""
        self.make()
        a = Thing("a", failures=[transient(), transient()])
        self.runner().run([block("base", a.step())])
        self.assertEqual(self.clock.slept, [5, 15])
        self.assertEqual(self.sys.calls.count("idle.wait_idle"), 3)
        self.assertEqual(a.present, "new")
        self.assertEqual(sum("[WARN]" in line for line in self.lines()), 2)

    def test_transient_gives_up(self) -> None:
        """After `retries` attempts the Transient is raised."""
        self.make()
        a = Thing("a", failures=[transient()] * 4)
        with self.assertRaises(Transient):
            self.runner().run([block("base", a.step())])
        self.assertEqual((a.applies, self.clock.slept), (4, [5, 15, 45]))

    def test_other_errors_not_retried(self) -> None:
        """A non-transient error stops at once; the block is not marked done."""
        self.make()
        a = Thing("a", failures=[CommandError(["x"], 1, "no")])
        with self.assertRaises(CommandError):
            self.runner().run([block("base", a.step())])
        self.assertEqual((a.applies, self.clock.slept, self.ctx.state.blocks_done), (1, [], []))

    def test_verify_error(self) -> None:
        """Apply that leaves check reporting a change is E-VERIFY."""
        self.make()
        with self.assertRaises(VerifyError) as cm:
            self.runner().run([block("base", Thing("a", stuck=True).step())])
        self.assertEqual(cm.exception.code, errors.E_VERIFY)

    def test_step_verify_runs(self) -> None:
        """The step's own verify runs after apply and can fail the run."""
        self.make()

        def bad(ctx: Ctx) -> None:
            """Live check fails."""
            raise OmveError(errors.E_VERIFY, "service not answering")

        with self.assertRaises(OmveError):
            self.runner().run([block("base", Thing("a").step(verify=bad))])

    def test_destructive_refused_with_yes(self) -> None:
        """--yes never confirms a destructive change; nothing is applied."""
        self.make(yes=True)
        t = Thing("a")
        step = Step("t.a", "wipe", lambda ctx: Change("wipe tank", destructive=True, confirm="tank"), t.apply)
        with self.assertRaises(Aborted):
            self.runner().run([block("storage", step)])
        self.assertEqual(t.applies, 0)

    def test_steps_generator_sees_earlier_changes(self) -> None:
        """steps() is consumed lazily: a later step can depend on an earlier apply."""
        self.make()
        a = Thing("a")

        def steps(ctx: Ctx):
            """Second step only exists once a is applied."""
            yield a.step()
            if a.present == "new":
                yield Thing("b").step()

        self.runner().run([Block("base", "Base", steps)])
        self.assertEqual(self.sys.calls, ["idle.wait_idle", "apply a", "idle.wait_idle", "apply b"])

    def test_not_root_skips_root_blocks(self) -> None:
        """Without root, blocks that need it print "skipped (not root)" and run no step."""
        self.make(plan=True)
        self.ctx.root = False
        a = Thing("a")
        free = Block(
            "preflight", "Preflight", lambda ctx: [Thing("p", present="new").step()], needs_root=False
        )
        self.runner().run([free, block("base", a.step())])
        self.assertEqual(
            self.lines(),
            ["== Preflight ==", "  [OK]   thing p", "== Base ==", "          skipped (not root)"],
        )

    def test_disabled_block_skipped(self) -> None:
        """Blocks off in the profile do not run."""
        self.make()
        self.runner().run([block("vms", Thing("a").step(), enabled=False)])
        self.assertEqual(self.lines(), [])


class RebootTest(Base):
    """NeedsReboot handling (AC7)."""

    def setUp(self) -> None:
        """A block whose first step needs a reboot."""
        self.k = Thing("kernel", failures=[NeedsReboot("new kernel")])
        self.after = Thing("after")
        self.blocks = [block("base", self.k.step(), self.after.step())]

    def test_reboot_pending_and_stop(self) -> None:
        """The run stops, records the boot id; without --reboot no reboot is done."""
        self.make()
        out = self.runner().run(self.blocks)
        self.assertEqual((out.exit_code, out.reboot), (EXIT_REBOOT, "new kernel"))
        self.assertEqual(self.ctx.state.reboot_pending, {"boot_id": "boot-1", "reason": "new kernel"})
        self.assertNotIn("host.reboot", self.sys.calls)
        self.assertEqual(self.after.applies, 0)
        self.assertEqual(self.ctx.state.blocks_done, [])

    def test_with_reboot_flag(self) -> None:
        """--reboot reboots."""
        self.make(reboot=True)
        self.runner().run(self.blocks)
        self.assertEqual(self.sys.calls[-1], "host.reboot")

    def test_same_boot_stops_early_new_boot_continues(self) -> None:
        """Same boot id: stop at once; after a reboot: pending cleared, run continues."""
        self.make()
        self.runner().run(self.blocks)
        state = self.ctx.state
        self.make()
        self.ctx.state = state
        out = self.runner().run(self.blocks)
        self.assertEqual((out.exit_code, self.sys.calls), (EXIT_REBOOT, []))
        self.sys.boot[0] = "boot-2"
        self.k.present = "new"
        out = self.runner().run(self.blocks)
        self.assertEqual(out.exit_code, EXIT_OK)
        self.assertIsNone(state.reboot_pending)
        self.assertEqual(self.after.present, "new")


class SelectTest(Base):
    """--only and E-ORDER."""

    def setUp(self) -> None:
        """preflight, base, access, vms(off)."""
        self.make()
        self.blocks = [block("preflight"), block("base"), block("access"), block("vms", enabled=False)]

    def names(self, only: str | None) -> list[str]:
        """Names selected."""
        return [b.name for b in select(self.blocks, self.ctx, only)]

    def test_all(self) -> None:
        """Without --only: every enabled block in order."""
        self.assertEqual(self.names(None), ["preflight", "base", "access"])

    def test_only_needs_earlier_done(self) -> None:
        """--only access needs base done (preflight never needed); then preflight + access run."""
        with self.assertRaises(OmveError) as cm:
            self.names("access")
        self.assertEqual(cm.exception.code, errors.E_ORDER)
        self.ctx.state.block_done("base")
        self.assertEqual(self.names("access"), ["preflight", "access"])
        self.assertEqual(self.names("preflight"), ["preflight"])

    def test_only_unknown_or_off(self) -> None:
        """Unknown or disabled block: E-ORDER."""
        for name in ("nope", "vms"):
            with self.subTest(name=name), self.assertRaises(OmveError) as cm:
                self.names(name)
            self.assertEqual(cm.exception.code, errors.E_ORDER)

    def test_plan_ignores_order(self) -> None:
        """plan --only works before earlier blocks are done."""
        self.make(plan=True)
        self.assertEqual(self.names("access"), ["preflight", "access"])


class RetryTest(unittest.TestCase):
    """retry()."""

    def test_backoff_capped(self) -> None:
        """More attempts than backoff entries reuse the last delay."""
        clock = FakeClock()
        fails = [transient()] * 5

        def fn() -> str:
            """Fail 5 times then succeed."""
            if fails:
                raise fails.pop()
            return "ok"

        self.assertEqual(retry(fn, 6, sleep=clock.sleep), "ok")
        self.assertEqual(clock.slept, [5, 15, 45, 120, 120])


class StateTest(unittest.TestCase):
    """state.json."""

    def test_roundtrip_and_mode(self) -> None:
        """Saved 0600 in a 0700 dir; load reads it back; missing file = fresh state."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "omve" / "state.json"
            s = State.load(path)
            self.assertEqual(s.blocks_done, [])
            s.start_run("apply", "/root/profile", "0.19.0", "t0")
            s.block_done("base")
            s.set_reboot_pending("b1", "kernel")
            s.confirm_ssh_keys()
            s.record("x")
            s.end_run("reboot", "t1")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            again = State.load(path)
            self.assertEqual(again.blocks_done, ["base"])
            self.assertTrue(again.ssh_keys_confirmed)
            self.assertEqual(again.reboot_pending, {"boot_id": "b1", "reason": "kernel"})
            run = json.loads(path.read_text())["last_run"]
            self.assertEqual((run["result"], run["changes"], run["end"]), ("reboot", 1, "t1"))

    def test_corrupt(self) -> None:
        """Unreadable JSON or a non-object is E-STATE."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            for text in ("{bad", "[]"):
                path.write_text(text)
                with self.subTest(text=text), self.assertRaises(OmveError) as cm:
                    State.load(path)
                self.assertEqual(cm.exception.code, errors.E_STATE)

    def test_memory_mode(self) -> None:
        """path None never writes."""
        s = State.load(None)
        s.block_done("base")
        self.assertEqual(s.blocks_done, ["base"])


if __name__ == "__main__":
    unittest.main()
