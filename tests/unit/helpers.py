"""Shared test helpers: fixture profiles copied with safe permissions, contexts over FakeSys."""

import atexit
import io
import os
import shutil
import tempfile
from pathlib import Path

from omve.blocks import base
from omve.engine.runner import Outcome, Runner
from omve.engine.state import State
from omve.engine.step import Ctx, Flags
from omve.profile.validate import load_profile
from omve.ui import Ui
from tests.fake import FakeClock, FakeSys

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "profiles"
DISKS = {
    "nvme-DISK_N1": "/dev/nvme0n1",
    "nvme-DISK_N2": "/dev/nvme1n1",
    "nvme-DISK_N3": "/dev/nvme2n1",
    "ata-DISK_A1": "/dev/sdb",
    "ata-DISK_A2": "/dev/sdc",
    "ata-DISK_B1": "/dev/sdd",
    "ata-DISK_B2": "/dev/sde",
}


def load_fixture(name: str, edit: dict[str, str] | None = None):
    """Load tests/fixtures/profiles/<name> from a 0700/0600 copy; edit = {file: new text}."""
    tmp = tempfile.mkdtemp(prefix="omve-test-")
    path = Path(tmp) / name
    shutil.copytree(FIXTURES / name, path)
    for f, text in (edit or {}).items():
        (path / f).parent.mkdir(parents=True, exist_ok=True)
        (path / f).write_text(text)
    for p in [path, *path.rglob("*")]:
        os.chmod(p, 0o700 if p.is_dir() else 0o600)
    atexit.register(shutil.rmtree, tmp, True)  # kept for the test: blocks read app files from it
    return load_profile(path)


class Bench:
    """A profile + FakeSys + memory state; run() runs blocks like `omve apply` / `omve plan`."""

    def __init__(self, fixture: str = "l1", edit: dict[str, str] | None = None) -> None:
        """Fresh machine with the fixture's disks present."""
        self.profile = load_fixture(fixture, edit)
        self.sys = FakeSys()
        self.sys.world.byid.update(DISKS)
        self.state = State()
        self.out = io.StringIO()

    def ctx(self, **flags: bool) -> Ctx:
        """A context for one run."""
        ui = Ui(yes=flags.get("yes", False), out=self.out, tty=lambda: None)
        return Ctx(self.profile, self.sys, ui, self.state, Flags(**flags))

    def run(self, blocks, only: str | None = None, **flags: bool) -> Outcome:
        """Run blocks; the output is kept in self.out."""
        self.state.changes = 0
        base._warned.clear()  # warn_once is once per run
        self.out.seek(0)
        self.out.truncate()
        return Runner(self.ctx(**flags), sleep=FakeClock().sleep).run(blocks, only)

    def lines(self, tag: str) -> list[str]:
        """Output lines with a tag, e.g. "[PLAN]", tag removed."""
        return [ln.split(tag, 1)[1].strip() for ln in self.out.getvalue().splitlines() if tag in ln]
