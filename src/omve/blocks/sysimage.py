"""Weekly system image through openmediavault-backup into the `backups` share (health step 7).
fsarchiver by default (copies used files only; restore proved in the VM, T8.2); Docker's image
folders are left out (downloaded again at start)."""

from collections.abc import Iterator

from omve.blocks.base import warn_once
from omve.engine.step import Change, Ctx, Step

PKG = "openmediavault-backup"
EXCLUDES = (
    "--exclude=/var/lib/docker --exclude=/var/lib/containerd --exclude=/var/cache/omve"
    " --exclude=/snapraid.content*"
)
SERVICE = "/etc/systemd/system/omve-sysbackup.service"
TIMER = "/etc/systemd/system/omve-sysbackup.timer"
SERVICE_TEXT = """# Managed by OMVE: weekly image of the system disk (openmediavault-backup).
[Unit]
Description=OMVE weekly system image (omv-backup)
After=local-fs.target zfs-mount.service

[Service]
Type=oneshot
ExecStart=/usr/sbin/omv-backup
"""
TIMER_TEXT = """# Managed by OMVE.
[Unit]
Description=OMVE weekly system image

[Timer]
OnCalendar=Sun *-*-* 05:00
Persistent=true
RandomizedDelaySec=15min

[Install]
WantedBy=timers.target
"""


def share_uuid(ctx: Ctx) -> str | None:
    """uuid of the OMV share `backups`."""
    shares = ctx.sys.omv.confdb_read("conf.system.sharedfolder") or []
    return next((s["uuid"] for s in shares if s.get("name") == "backups"), None)


def wanted(ctx: Ctx, cur: dict) -> dict:
    """Backup.set parameters (root, and extraoptions of other methods, kept)."""
    img = ctx.profile.server.health.system_image
    extra = EXCLUDES if img.method == "fsarchiver" else cur.get("extraoptions", "")
    return {
        "sharedfolderref": share_uuid(ctx),
        "method": img.method,
        "root": cur.get("root", ""),
        "extraoptions": extra,
        "keep": img.keep,
        "keepmode": "count",
        "passwd": "",
        "verbose": False,
    }


def _settings_check(ctx: Ctx) -> Change | None:
    """Plugin installed and set as wanted."""
    img = ctx.profile.server.health.system_image
    what = Change(f"weekly system image ({img.method}, keep {img.keep}) in the backups share")
    if not ctx.sys.apt.installed(PKG):
        return what
    if share_uuid(ctx) is None:  # storage makes it; only missing when run out of order (plan)
        warn_once(ctx, "no `backups` share yet: the weekly system image is set after the storage block")
        return None
    cur = ctx.sys.omv.call("Backup", "get")
    want = wanted(ctx, cur)
    return None if all(cur.get(k) == v for k, v in want.items() if k != "passwd") else what


def _settings_apply(ctx: Ctx) -> None:
    """Install, Backup.set (the health apply step applies it)."""
    if not ctx.sys.apt.installed(PKG):
        ctx.sys.apt.install(PKG)
    if share_uuid(ctx) is not None:
        ctx.sys.omv.call("Backup", "set", wanted(ctx, ctx.sys.omv.call("Backup", "get")))


def _timer_check(ctx: Ctx) -> Change | None:
    """Units written, timer enabled."""
    f = ctx.sys.files
    if (
        f.read_text(SERVICE) == SERVICE_TEXT
        and f.read_text(TIMER) == TIMER_TEXT
        and ctx.sys.systemd.is_enabled("omve-sysbackup.timer")
    ):
        return None
    return Change("system image every Sunday at 05:00")


def _timer_apply(ctx: Ctx) -> None:
    """Write units, enable the timer."""
    f = ctx.sys.files
    f.write_if_changed(SERVICE, SERVICE_TEXT)
    f.write_if_changed(TIMER, TIMER_TEXT)
    ctx.sys.systemd.daemon_reload()
    ctx.sys.systemd.enable_now("omve-sysbackup.timer")


def steps(ctx: Ctx) -> Iterator[Step]:
    """Settings, then the timer."""
    yield Step("health.system-image", "weekly system image", _settings_check, _settings_apply)
    yield Step("health.system-image-timer", "system image timer", _timer_check, _timer_apply, idle=False)
