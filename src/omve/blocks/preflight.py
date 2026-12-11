"""Block preflight: every check runs (nothing changes), then one PreflightError lists the failures."""

import re
from collections.abc import Callable, Iterator

from omve import errors as E
from omve.engine.step import Block, Ctx, Step
from omve.errors import PreflightError, Problem

URLS = (
    "https://deb.debian.org/debian/dists/trixie/Release",
    "https://packages.openmediavault.org/public/dists/synchrony/InRelease",
    "https://openmediavault-plugin-developers.github.io/packages/debian/dists/synchrony/InRelease",
    "https://download.proxmox.com/debian/pve/dists/trixie/Release",
    "https://download.docker.com/linux/debian/dists/trixie/Release",
)
DOCKER_CONFLICTS = ("docker.io", "docker-compose", "docker-doc", "docker-buildx", "podman-docker")


def storage_disks(profile) -> list[str]:
    """Every by-id name the storage profile uses (fast vdevs, hdd vdevs or array disks)."""
    st = profile.storage
    names = [d for v in st.fast.vdevs for d in v.disks]
    if st.hdd is not None:
        names += [d for v in st.hdd.vdevs for d in v.disks] + list(st.hdd.data) + list(st.hdd.parity)
    return names


def _os(ctx: Ctx) -> str | None:
    """Debian 13 on amd64."""
    rel = ctx.sys.host.os_release()
    arch = ctx.sys.host.dpkg_arch()
    if rel.get("ID") == "debian" and rel.get("VERSION_ID") == "13" and arch == "amd64":
        return None
    return f"needs Debian 13 amd64, found {rel.get('ID')} {rel.get('VERSION_ID')} {arch}"


def _omv(ctx: Ctx) -> str | None:
    """OpenMediaVault 8."""
    ver = ctx.sys.apt.version("openmediavault")
    return None if ver and ver.startswith("8.") else f"needs OpenMediaVault 8, found {ver or 'none'}"


def _compose(ctx: Ctx) -> str | None:
    """OMV's Compose plugin rewrites daemon.json: it must not be installed."""
    if ctx.sys.apt.installed("openmediavault-compose"):
        return "openmediavault-compose is installed: remove it in OMV (System > Plugins) first"
    return None


def _dockerio(ctx: Ctx) -> str | None:
    """Debian's Docker packages conflict with Docker's own; OMVE never removes them itself."""
    found = [p for p in DOCKER_CONFLICTS if ctx.sys.apt.installed(p)]
    return f"remove these packages first: {' '.join(found)}" if found else None


def _system_usb(ctx: Ctx) -> str | None:
    """A USB system disk (no SMART, wears out) is refused unless --allow-usb-system-disk."""
    disk = ctx.sys.disks.system_disk()
    if ctx.sys.disks.transport(disk) != "usb":
        return None
    if ctx.flags.allow_usb_system_disk:
        ctx.ui.warn(
            f"system disk {disk} is on USB: allowed for this run by --allow-usb-system-disk (not recommended)"
        )
        return None
    return (
        f"system disk {disk} is on USB: not supported (no SMART, wears out); "
        "use an SSD/HDD (or --allow-usb-system-disk)"
    )


def _kvm(ctx: Ctx) -> str | None:
    """Virtual machines need CPU virtualisation and /dev/kvm."""
    if not ctx.profile.server.features.vms:
        return None
    flags = re.search(r"\b(vmx|svm)\b", ctx.sys.host.cpuinfo())
    if flags and ctx.sys.host.exists("/dev/kvm"):
        return None
    return "no CPU virtualisation (vmx/svm) or /dev/kvm: enable it in the BIOS, or set features.vms: false"


def _internet(ctx: Ctx) -> str | None:
    """Every package source answers."""
    bad = [u for u in URLS if not ctx.sys.host.url_ok(u)]
    return f"no answer from: {', '.join(bad)}" if bad else None


CHECKS: tuple[tuple[str, str, Callable[[Ctx], str | None]], ...] = (
    ("os", E.E_PREFLIGHT_OS, _os),
    ("omv", E.E_PREFLIGHT_OMV, _omv),
    ("compose plugin", E.E_PREFLIGHT_COMPOSE, _compose),
    ("docker.io", E.E_PREFLIGHT_DOCKERIO, _dockerio),
    ("system disk", E.E_PREFLIGHT_USB, _system_usb),
    ("kvm", E.E_PREFLIGHT_KVM, _kvm),
    ("internet", E.E_PREFLIGHT_NET, _internet),
)


def _disks(ctx: Ctx) -> list[Problem]:
    """Every storage disk exists under /dev/disk/by-id and none is the system disk."""
    system = ctx.sys.disks.system_disk()
    ctx.ui.info(f"system disk: {system} ({ctx.sys.disks.transport(system) or 'unknown transport'})")
    problems = []
    for name in storage_disks(ctx.profile):
        dev = ctx.sys.disks.by_id(name)
        if dev is None:
            problems.append(Problem("storage.yaml", name, E.E_DISK_MISSING, f"disk {name} not found"))
        elif ctx.sys.disks.parent_disk(dev) == system:
            problems.append(Problem("storage.yaml", name, E.E_DISK_SYSTEM, f"{name} is the system disk"))
    return problems


def run_checks(ctx: Ctx) -> list[Problem]:
    """Run every check, print [OK] for the passing ones, return the failures (cli prints them)."""
    failed: list[Problem] = []
    for name, code, fn in CHECKS:
        text = fn(ctx)
        if text is None:
            ctx.ui.ok(name)
        else:
            failed.append(Problem("", name, code, text))
    disk_problems = _disks(ctx)
    if not disk_problems:
        ctx.ui.ok("disks")
    return failed + disk_problems


def steps(ctx: Ctx) -> Iterator[Step]:
    """No steps: checks run here; any failure stops the run (not root: server checks skipped)."""
    if not ctx.root:
        ctx.ui.info("server not checked (not root)")
        return
    failed = run_checks(ctx)
    if failed:
        raise PreflightError(failed)
    yield from ()


BLOCK = Block("preflight", "Preflight", steps, needs_root=False)
