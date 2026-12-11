"""Block dashboard: SpyTower's contract files and the openmediavault-omve plugin built from this
tree (specs/rebuild/blocks/6-vms-health-dashboard.md)."""

import re
import tempfile
from collections.abc import Iterator

from omve.blocks import access
from omve.blocks.base import source_root
from omve.engine.step import Block, Change, Ctx, Step

EVENTS_CONF = "/etc/omve/events.conf"
VAR_LIB_OMVE = "/var/lib/omve"
PLUGIN = "openmediavault-omve"


EVENTS_DIR = "/var/lib/omve/events"  # on the system disk (0.20)


def events_text(ctx: Ctx) -> str:
    """/etc/omve/events.conf."""
    return f"DIR={EVENTS_DIR}\nKEEP_MONTHS={ctx.profile.server.events.keep_months}\n"


def _language_check(ctx: Ctx) -> Change | None:
    """Same language file the banner uses."""
    want = access.language(ctx) + "\n"
    return (
        None if ctx.sys.files.read_text(access.LANGUAGE_FILE) == want else Change(f"language {want.strip()}")
    )


def _language_apply(ctx: Ctx) -> None:
    """Write it."""
    ctx.sys.files.ensure_dir("/etc/omve")
    ctx.sys.files.write_if_changed(access.LANGUAGE_FILE, access.language(ctx) + "\n")


def _events_check(ctx: Ctx) -> Change | None:
    """events.conf and the folder (0700 root)."""
    f = ctx.sys.files
    if f.read_text(EVENTS_CONF) == events_text(ctx) and f.owner_mode(EVENTS_DIR) == (
        "root",
        "root",
        0o700,
    ):
        return None
    return Change(f"events kept {ctx.profile.server.events.keep_months} months in {EVENTS_DIR}")


def _events_apply(ctx: Ctx) -> None:
    """Write, make the folder (/var/lib/omve 0755 root first when missing)."""
    f = ctx.sys.files
    f.write_if_changed(EVENTS_CONF, events_text(ctx))
    if f.owner_mode(VAR_LIB_OMVE) is None:
        f.ensure_dir(VAR_LIB_OMVE, 0o755)
        f.set_owner_mode(VAR_LIB_OMVE, "root", "root", 0o755)
    f.ensure_dir(EVENTS_DIR, 0o700)
    f.set_owner_mode(EVENTS_DIR, "root", "root", 0o700)


def plugin_src() -> str:
    """The plugin tree shipped with this omve."""
    return str(source_root() / "plugin" / PLUGIN)


def plugin_version(ctx: Ctx) -> str:
    """Version in the plugin's DEBIAN/control."""
    text = ctx.sys.files.read_text(f"{plugin_src()}/DEBIAN/control") or ""
    m = re.search(r"(?m)^Version: (\S+)", text)
    return m.group(1) if m else ""


def _plugin_check(ctx: Ctx) -> Change | None:
    """Installed version = the tree's."""
    want = plugin_version(ctx)
    have = ctx.sys.apt.version(PLUGIN)
    return None if have == want else Change(f"SpyTower {want}" + (f" (now {have})" if have else ""))


def _plugin_apply(ctx: Ctx) -> None:
    """Build the .deb in a private temp folder, install it, show the page address."""
    with tempfile.TemporaryDirectory(prefix="omve-plugin-") as tmp:
        deb = ctx.sys.apt.build_deb(plugin_src(), tmp)
        ctx.sys.apt.install_file(deb)
    ip = ctx.sys.users.first_ip()
    ctx.ui.info(f"SpyTower: http://{ip or '<server>'}/spytower/")


def steps(ctx: Ctx) -> Iterator[Step]:
    """Language, events, plugin."""
    yield Step("dashboard.language", "language", _language_check, _language_apply, idle=False)
    yield Step("dashboard.events", "events", _events_check, _events_apply, idle=False)
    yield Step("dashboard.plugin", "SpyTower plugin", _plugin_check, _plugin_apply)


def enabled(ctx: Ctx) -> bool:
    """On with features.dashboard."""
    return ctx.profile.server.features.dashboard


BLOCK = Block("dashboard", "Dashboard (SpyTower)", steps, enabled)
