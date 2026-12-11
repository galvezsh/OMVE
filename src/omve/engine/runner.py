"""The runner: blocks in fixed order, each step check -> (plan | confirm -> idle -> apply) -> re-check."""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from omve.engine.retry import retry
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import E_ORDER, NeedsReboot, OmveError, Transient, VerifyError

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_REBOOT = 3
EXIT_ABORTED = 4
PREFLIGHT = "preflight"
SKIPPED = "skipped (not root)"


@dataclass(frozen=True)
class Outcome:
    """How a run ended: changes made, changes planned, reboot reason (if any), exit code."""

    changes: int
    planned: int
    reboot: str | None
    exit_code: int


def select(blocks: Sequence[Block], ctx: Ctx, only: str | None) -> list[Block]:
    """Enabled blocks to run; with --only, preflight + that block (earlier blocks must be done)."""
    enabled = [b for b in blocks if b.enabled(ctx)]
    if only is None:
        return enabled
    names = [b.name for b in blocks]
    if only not in names:
        raise OmveError(E_ORDER, f"unknown block {only!r}", "blocks: " + ", ".join(names))
    target = next(b for b in blocks if b.name == only)
    if not target.enabled(ctx):
        raise OmveError(E_ORDER, f"block {only} is off in the profile")
    earlier = [b for b in enabled[: enabled.index(target)] if b.name != PREFLIGHT]
    missing = [b.name for b in earlier if b.name not in ctx.state.blocks_done]
    if missing and not ctx.flags.plan:
        raise OmveError(
            E_ORDER,
            f"{only} needs these blocks done first: {', '.join(missing)}",
            "run `omve apply` without --only",
        )
    first = [b for b in enabled if b.name == PREFLIGHT and b is not target]
    return first + [target]


class Runner:
    """Runs blocks against a context; sleep is injectable so tests never wait."""

    def __init__(self, ctx: Ctx, *, sleep: Callable[[float], None] = time.sleep) -> None:
        """Keep the context and the sleep function."""
        self.ctx = ctx
        self.sleep = sleep
        self.planned = 0

    def run(self, blocks: Sequence[Block], only: str | None = None) -> Outcome:
        """Run the selected blocks; stop early while a reboot asked in this same boot is pending."""
        ctx = self.ctx
        if not ctx.flags.plan and self._reboot_still_pending():
            return Outcome(0, 0, ctx.state.reboot_pending["reason"], EXIT_REBOOT)  # type: ignore[index]
        for block in select(blocks, ctx, only):
            ctx.ui.title(block.title)
            if block.needs_root and not ctx.root:
                ctx.ui.info(SKIPPED)
                continue
            for step in block.steps(ctx):
                try:
                    self._step(step)
                except NeedsReboot as nr:
                    return self._reboot(nr.reason)
            if not ctx.flags.plan:
                ctx.state.block_done(block.name)
        return Outcome(ctx.state.changes, self.planned, None, EXIT_OK)

    def _reboot_still_pending(self) -> bool:
        """True when a reboot was asked during the current boot; a reboot since clears it."""
        pending = self.ctx.state.reboot_pending
        if pending is None:
            return False
        if pending.get("boot_id") == self.ctx.sys.host.boot_id():
            self.ctx.ui.warn(f"Reboot still needed ({pending.get('reason')}): reboot, then run `omve apply`")
            return True
        self.ctx.state.clear_reboot_pending()
        return False

    def _step(self, step: Step) -> None:
        """check -> plan line, or confirm + apply (with idle wait and retries) + re-check + verify."""
        ctx = self.ctx
        change = step.check(ctx)
        if change is None:
            ctx.ui.ok(step.title)
            return
        if ctx.flags.plan:
            ctx.ui.plan(change.text)
            self.planned += 1
            return
        if change.destructive:
            ctx.ui.confirm_typed(change)
        try:
            retry(
                lambda: step.apply(ctx),
                step.retries,
                sleep=self.sleep,
                before=ctx.sys.idle.wait_idle if step.idle else None,
                on_retry=lambda exc, n, delay: self._warn_retry(step, exc, n, delay),
            )
        except NeedsReboot:
            ctx.ui.done(change.text)
            ctx.state.record(step.id)
            raise
        self._verify(step, change)
        ctx.ui.done(change.text)
        ctx.state.record(step.id)

    def _verify(self, step: Step, change: Change) -> None:
        """Generic verify (check must now be None) and the step's own live checks."""
        after = step.check(self.ctx)
        if after is not None:
            raise VerifyError(step.id, after.text)
        if step.verify is not None:
            step.verify(self.ctx)

    def _warn_retry(self, step: Step, exc: Transient, attempt: int, delay: int) -> None:
        """Tell the user a temporary failure is being retried."""
        self.ctx.ui.warn(f"{step.title}: temporary failure, retry {attempt} in {delay}s")
        self.ctx.ui.info(exc.message)

    def _reboot(self, reason: str) -> Outcome:
        """Record the pending reboot; reboot now with --reboot, else tell the user."""
        ctx = self.ctx
        ctx.state.set_reboot_pending(ctx.sys.host.boot_id(), reason)
        if ctx.flags.reboot:
            ctx.ui.warn(f"Rebooting now ({reason}); run `omve apply` again when it is back")
            ctx.sys.host.reboot()
        else:
            ctx.ui.warn(f"Reboot needed ({reason}): reboot, then run `omve apply` again")
        return Outcome(ctx.state.changes, self.planned, reason, EXIT_REBOOT)
