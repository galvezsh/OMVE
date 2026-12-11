"""Steps and blocks: what the runner checks, applies and verifies."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from omve.engine.state import State
from omve.ui import Ui


@dataclass(frozen=True)
class Change:
    """What a check found different; destructive changes need a typed confirmation (confirm = name)."""

    text: str
    destructive: bool = False
    confirm: str | None = None


@dataclass(frozen=True)
class Flags:
    """Command-line switches the steps and the runner look at."""

    plan: bool = False
    yes: bool = False
    reboot: bool = False
    confirm_ssh_keys: bool = False
    allow_usb_system_disk: bool = False


@dataclass
class Ctx:
    """Everything a step gets: profile model, system facade, ui, state and flags."""

    profile: Any
    sys: Any
    ui: Ui
    state: State
    flags: Flags = field(default_factory=Flags)
    root: bool = True


@dataclass
class Step:
    """One desired thing: check (never changes anything) -> apply -> check again (+ verify)."""

    id: str
    title: str
    check: Callable[[Ctx], Change | None]
    apply: Callable[[Ctx], None]
    verify: Callable[[Ctx], None] | None = None
    idle: bool = True
    retries: int = 4


def _always(ctx: Ctx) -> bool:
    """Default: the block is enabled."""
    return True


@dataclass(frozen=True)
class Block:
    """A group of steps run in a fixed place of the order; steps() is a generator over the context.

    needs_root: without root (laptop) plan/check print "skipped (not root)" instead of its steps.
    """

    name: str
    title: str
    steps: Callable[[Ctx], Iterable[Step]]
    enabled: Callable[[Ctx], bool] = _always
    needs_root: bool = True
