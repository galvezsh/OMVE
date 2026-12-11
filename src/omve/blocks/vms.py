"""Block vms: OMV's KVM plugin, libvirt-guests shutdown settings, the omve-vms storage pool
(specs/rebuild/blocks/6-vms-health-dashboard.md). features.vms off: nothing of KVM is touched."""

import re
from collections.abc import Iterator

from omve.blocks.base import warn_once
from omve.engine.step import Block, Change, Ctx, Step

GUESTS = "/etc/default/libvirt-guests"
POOL = "omve-vms"


def guests_values(ctx: Ctx) -> dict[str, str]:
    """libvirt-guests keys OMVE sets (Debian's 300 s held every power-off with an ACPI-deaf VM)."""
    return {
        "ON_SHUTDOWN": "shutdown",
        "SHUTDOWN_TIMEOUT": str(ctx.profile.server.vms.shutdown_timeout),
        "PARALLEL_SHUTDOWN": "4",
    }


def guests_text(current: str, want: dict[str, str]) -> str:
    """The file with those keys replaced (commented or not) or appended; the rest kept."""
    lines = current.splitlines()
    seen = set()
    out = []
    for ln in lines:
        m = re.match(r"^\s*#?\s*([A-Z_]+)=", ln)
        if m and m.group(1) in want:
            if m.group(1) in seen:
                continue
            seen.add(m.group(1))
            out.append(f"{m.group(1)}={want[m.group(1)]}")
        else:
            out.append(ln)
    out += [f"{k}={v}" for k, v in want.items() if k not in seen]
    return "\n".join(out) + "\n"


def _plugin_check(ctx: Ctx) -> Change | None:
    """Plugin installed, libvirtd on."""
    s = ctx.sys
    if (
        s.apt.installed("openmediavault-kvm")
        and s.systemd.is_active("libvirtd.service")
        and s.systemd.is_enabled("libvirtd.service")
    ):
        return None
    return Change("OMV's KVM plugin and libvirtd")


def _plugin_apply(ctx: Ctx) -> None:
    """Install, enable."""
    if not ctx.sys.apt.installed("openmediavault-kvm"):
        ctx.sys.apt.install("openmediavault-kvm")
    ctx.sys.systemd.enable_now("libvirtd.service")


def _guests_check(ctx: Ctx) -> Change | None:
    """The three keys as wanted."""
    cur = ctx.sys.files.read_text(GUESTS) or ""
    want = guests_values(ctx)
    have = dict(re.findall(r"(?m)^([A-Z_]+)=(\S*)\s*$", cur))
    if all(have.get(k) == v for k, v in want.items()):
        return None
    return Change(f"guests shut down within {want['SHUTDOWN_TIMEOUT']} s at power-off")


def _guests_apply(ctx: Ctx) -> None:
    """Replace or append the keys."""
    cur = ctx.sys.files.read_text(GUESTS) or ""
    ctx.sys.files.write_if_changed(GUESTS, guests_text(cur, guests_values(ctx)))


def target(ctx: Ctx) -> str:
    """<F mp>/vms."""
    return f"{ctx.profile.storage.fast.mountpoint}/vms"


def _pool_check(ctx: Ctx) -> Change | None:
    """Defined at the target, running, autostart."""
    if not ctx.sys.apt.installed("openmediavault-kvm"):
        return Change(f"libvirt pool {POOL} (after the plugin)")
    i = ctx.sys.virt.pool_info(POOL)
    if i and i.get("Target") == target(ctx) and i.get("State") == "running" and i.get("Autostart") == "yes":
        return None
    if i and i.get("Target") not in ("", target(ctx)):
        warn_once(ctx, f"libvirt pool {POOL} points at {i.get('Target')}, not {target(ctx)}: left as it is")
        return None
    return Change(f"libvirt pool {POOL} in {target(ctx)}")


def _pool_apply(ctx: Ctx) -> None:
    """Define, start, autostart."""
    v = ctx.sys.virt
    i = v.pool_info(POOL)
    if i is None:
        v.pool_define_dir(POOL, target(ctx))
        i = v.pool_info(POOL) or {}
    if i.get("State") != "running":
        v.pool_start(POOL)
    if i.get("Autostart") != "yes":
        v.pool_autostart(POOL)


def _apply_check(ctx: Ctx) -> Change | None:
    """Nothing pending in OMV."""
    return Change("apply OMV's pending changes") if ctx.sys.omv.is_dirty() else None


def steps(ctx: Ctx) -> Iterator[Step]:
    """Plugin, guests, pool, apply."""
    yield Step("vms.plugin", "KVM plugin", _plugin_check, _plugin_apply)
    yield Step("vms.guests", "guests stop at power-off", _guests_check, _guests_apply, idle=False)
    yield Step("vms.pool", f"pool {POOL}", _pool_check, _pool_apply, idle=False)
    yield Step("vms.apply", "OMV changes applied", _apply_check, lambda c: c.sys.omv.apply_changes())


def enabled(ctx: Ctx) -> bool:
    """On with features.vms."""
    return ctx.profile.server.features.vms


BLOCK = Block("vms", "Virtual machines", steps, enabled)
