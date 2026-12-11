"""Run state in /var/lib/omve/state.json (0600): blocks done, pending reboot, last run."""

import json
from pathlib import Path
from typing import Any

from omve.errors import E_STATE, OmveError
from omve.system.files import write_atomic

DEFAULT_PATH = Path("/var/lib/omve/state.json")


def _empty() -> dict[str, Any]:
    """A fresh state."""
    return {
        "profile": None,
        "version": None,
        "blocks_done": [],
        "reboot_pending": None,
        "ssh_keys_confirmed": False,
        "last_run": None,
        "done": [],
        "values": {},
    }


class State:
    """The state file; path None keeps it in memory only (plan, check, laptop)."""

    def __init__(self, path: Path | None = None, data: dict[str, Any] | None = None) -> None:
        """Wrap state data (defaults filled in)."""
        self.path = path
        self.data = _empty() | (data or {})
        self.changes = 0

    @classmethod
    def load(cls, path: Path | None = DEFAULT_PATH) -> "State":
        """Read the state file (missing = fresh state); unreadable or not an object = E-STATE."""
        if path is None or not path.exists():
            return cls(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            hint = f"move {path} away to start fresh"
            raise OmveError(E_STATE, f"cannot read {path}: {exc}", hint) from None
        if not isinstance(data, dict):
            raise OmveError(E_STATE, f"{path} is not a JSON object", f"move {path} away to start fresh")
        return cls(path, data)

    def save(self) -> None:
        """Write the state atomically (0600, dir 0700); no-op in memory mode."""
        if self.path is None:
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_atomic(self.path, json.dumps(self.data, indent=2, sort_keys=True) + "\n", 0o600)

    # --- blocks -------------------------------------------------------------------------------
    @property
    def blocks_done(self) -> list[str]:
        """Names of the blocks that finished at least once."""
        return list(self.data["blocks_done"])

    def block_done(self, name: str) -> None:
        """Mark a block as finished."""
        if name not in self.data["blocks_done"]:
            self.data["blocks_done"].append(name)
            self.save()

    def record(self, step_id: str) -> None:
        """Count a change made by a step in this run."""
        self.changes += 1

    # --- once-only steps and stored values --------------------------------------------------
    def is_done(self, key: str) -> bool:
        """True when a once-only action (e.g. base.upgrade) already ran on this server."""
        return key in self.data["done"]

    def mark_done(self, key: str) -> None:
        """Remember that a once-only action ran."""
        if key not in self.data["done"]:
            self.data["done"].append(key)
            self.save()

    def get(self, key: str) -> Any:
        """A stored value (e.g. writecache_applied), or None."""
        return self.data["values"].get(key)

    def put(self, key: str, value: Any) -> None:
        """Store a value."""
        if self.data["values"].get(key) != value:
            self.data["values"][key] = value
            self.save()

    # --- reboot -------------------------------------------------------------------------------
    @property
    def reboot_pending(self) -> dict[str, str] | None:
        """{boot_id, reason} of a reboot asked for, or None."""
        return self.data["reboot_pending"]

    def set_reboot_pending(self, boot_id: str, reason: str) -> None:
        """Remember that a reboot is needed (asked during the boot boot_id)."""
        self.data["reboot_pending"] = {"boot_id": boot_id, "reason": reason}
        self.save()

    def clear_reboot_pending(self) -> None:
        """Forget the pending reboot (the machine rebooted)."""
        if self.data["reboot_pending"] is not None:
            self.data["reboot_pending"] = None
            self.save()

    # --- SSH keys -----------------------------------------------------------------------------
    @property
    def ssh_keys_confirmed(self) -> bool:
        """True once the owner confirmed that key login works."""
        return bool(self.data["ssh_keys_confirmed"])

    def confirm_ssh_keys(self) -> None:
        """Remember that key login was confirmed."""
        self.data["ssh_keys_confirmed"] = True
        self.save()

    # --- runs ---------------------------------------------------------------------------------
    def start_run(self, command: str, profile: str | None, version: str, now: str) -> None:
        """Record the start of a run."""
        self.data.update(profile=profile, version=version)
        self.data["last_run"] = {"command": command, "start": now, "end": None, "result": "running"}
        self.save()

    def end_run(self, result: str, now: str) -> None:
        """Record how the run ended (ok, error, reboot, aborted, interrupted) and its changes."""
        run = self.data["last_run"] or {}
        run.update(end=now, result=result, changes=self.changes)
        self.data["last_run"] = run
        self.save()
