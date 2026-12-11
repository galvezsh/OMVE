"""systemd: units and services (start, stop, restart, state)."""

from omve.system import proc


def _unit(name: str) -> str:
    """A unit name, checked (never an option)."""
    if not name or name.startswith("-") or "/" in name:
        raise ValueError(f"not a unit name: {name!r}")
    return name


def daemon_reload() -> None:
    """systemctl daemon-reload."""
    proc.run(["systemctl", "daemon-reload"])


def is_active(unit: str) -> bool:
    """True when the unit is active."""
    return proc.run(["systemctl", "is-active", "--quiet", _unit(unit)], check=False, quiet=True).rc == 0


def is_enabled(unit: str) -> bool:
    """True when the unit is enabled."""
    return proc.run(["systemctl", "is-enabled", "--quiet", _unit(unit)], check=False, quiet=True).rc == 0


def start(unit: str) -> None:
    """Start a unit."""
    proc.run(["systemctl", "start", _unit(unit)])


def stop(unit: str, *, check: bool = True) -> None:
    """Stop a unit (check=False ignores errors)."""
    proc.run(["systemctl", "stop", _unit(unit)], check=check)


def restart(unit: str) -> None:
    """Restart a unit."""
    proc.run(["systemctl", "restart", _unit(unit)])


def reset_failed(unit: str) -> None:
    """Forget a unit's failed state (errors ignored)."""
    proc.run(["systemctl", "reset-failed", _unit(unit)], check=False)


def enable_now(unit: str) -> None:
    """Enable and start a unit."""
    proc.run(["systemctl", "enable", "--now", _unit(unit)])


def disable_now(unit: str) -> None:
    """Disable and stop a unit."""
    proc.run(["systemctl", "disable", "--now", _unit(unit)], check=False)


def mount_unit(path: str) -> str:
    """Name of the mount unit of a path (systemd-escape -p --suffix=mount)."""
    return proc.run(["systemd-escape", "-p", "--suffix=mount", path], quiet=True).out.strip()
