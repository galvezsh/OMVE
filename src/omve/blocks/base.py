"""Block base: apt settings, self-install, upgrade, omv-extras, Proxmox kernel, ZFS, memory, tools,
system-disk care (specs/rebuild/blocks/1-preflight-base.md). Kernel stage first: a reboot follows it."""

import hashlib
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path

from omve import VERSION
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import E_VERIFY, E_ZFS_DKMS, NeedsReboot, OmveError

GIB = 1024**3
APT_CONF = "/etc/apt/apt.conf.d/90omve"
APT_CONF_TEXT = 'DPkg::Lock::Timeout "600";\nAcquire::Retries "5";\n'
LIB = Path("/usr/local/lib/omve")
LINK = "/usr/local/sbin/omve"
VERSION_FILE = "/etc/omve/version"
TREE = ("omve", "src", "files", "plugin")
EXTRAS_URL = "https://github.com/OpenMediaVault-Plugin-Developers/packages/raw/master/install"
INSTALLPROXMOX = "/usr/sbin/omv-installproxmox"
PVE_VERSION = re.compile(r"^[6-9]\.[0-9]{1,2}$")
ARC_CONF = "/etc/modprobe.d/zfs-omve.conf"
ARC_PARAM = "/sys/module/zfs/parameters/zfs_arc_max"
TOOLS = [
    "htop",
    "btop",
    "tmux",
    "iotop",
    "powertop",
    "lm-sensors",
    "hdparm",
    "hd-idle",
    "curl",
    "wget",
    "fastfetch",
    "sudo",
    "usbutils",
    "pciutils",
    "lshw",
    "ethtool",
    "python3-yaml",
    "xfsprogs",
    "gdisk",
    "acl",
    "attr",
    "jq",
]
ZRAM_CONF = "/etc/systemd/zram-generator.conf"
ZRAM_TEXT = "[zram0]\nzram-size = ram * 50 / 100\ncompression-algorithm = zstd\nswap-priority = 100\n"
WRITECACHE = "conf.service.writecache"
RESUME = "/etc/initramfs-tools/conf.d/resume"
FSTAB = "/etc/fstab"
FSTAB_BAK = "/etc/fstab.omve-bak"
SWAP_MARK = "# omve: system disk swap turned off"
JOURNALD = "/etc/systemd/journald.conf.d/60-omve.conf"
JOURNALD_TEXT = "[Journal]\nSystemMaxUse=64M\nRuntimeMaxUse=64M\n"
EFI_REMOVABLE = "/boot/efi/EFI/BOOT/BOOTX64.EFI"
EFI_DEBCONF = "grub-efi-amd64 grub2/force_efi_extra_removable boolean true"

_warned: set[str] = set()


def warn_once(ctx: Ctx, text: str) -> None:
    """Warn only once per run (checks run twice: before and after apply)."""
    if text not in _warned:
        _warned.add(text)
        ctx.ui.warn(text)


def file_step(sid: str, title: str, path: str, text: str, after: Callable[[Ctx], None] | None = None) -> Step:
    """A step that keeps a root-owned file with exact content (after() runs when it changed)."""

    def check(ctx: Ctx) -> Change | None:
        """Content equal = nothing to do."""
        return None if ctx.sys.files.read_text(path) == text else Change(f"write {path}")

    def apply(ctx: Ctx) -> None:
        """Write it, then run the follow-up."""
        ctx.sys.files.ensure_dir(str(Path(path).parent))
        if ctx.sys.files.write_if_changed(path, text) and after is not None:
            after(ctx)

    return Step(sid, title, check, apply, idle=False)


def pkg_step(sid: str, title: str, pkg: str) -> Step:
    """A step that installs one package."""

    def check(ctx: Ctx) -> Change | None:
        """Installed = nothing to do."""
        return None if ctx.sys.apt.installed(pkg) else Change(f"install {pkg}")

    def apply(ctx: Ctx) -> None:
        """apt install."""
        ctx.sys.apt.install(pkg)

    return Step(sid, title, check, apply)


def once_step(sid: str, title: str, text: str, action: Callable[[Ctx], None]) -> Step:
    """A step that runs one time per server (remembered in state.done)."""

    def check(ctx: Ctx) -> Change | None:
        """Done before = nothing to do."""
        return None if ctx.state.is_done(sid) else Change(text)

    def apply(ctx: Ctx) -> None:
        """Run it and remember."""
        action(ctx)
        ctx.state.mark_done(sid)

    return Step(sid, title, check, apply)


# --- 2 self-install ---------------------------------------------------------------------------
def source_root() -> Path:
    """The tree this omve runs from (the folder holding the launcher)."""
    return Path(__file__).resolve().parents[3]


def _self_check(ctx: Ctx) -> Change | None:
    """The installed copy equals the running tree, linked and versioned."""
    f = ctx.sys.files
    src = source_root()
    same_tree = src == LIB or f.tree_digest(src, TREE) == f.tree_digest(LIB, TREE)
    if same_tree and f.readlink(LINK) == str(LIB / "omve") and f.read_text(VERSION_FILE) == VERSION + "\n":
        return None
    return Change(f"install omve {VERSION} in {LIB}")


def _self_apply(ctx: Ctx) -> None:
    """Copy the tree, link the command, write the version."""
    f = ctx.sys.files
    if source_root() != LIB:
        f.ensure_dir(str(LIB))
        f.sync_tree(source_root(), LIB, TREE, exec_files=("omve",))
    f.symlink(str(LIB / "omve"), LINK)
    f.ensure_dir("/etc/omve")
    f.write_if_changed(VERSION_FILE, VERSION + "\n")


# --- 3 OMV pending changes, 5-6 omv-extras ----------------------------------------------------
def _pending_check(ctx: Ctx) -> Change | None:
    """OMV has no unapplied changes."""
    return Change("apply OMV's pending changes") if ctx.sys.omv.is_dirty() else None


def _extras_apply(ctx: Ctx) -> None:
    """Run omv-extras' official installer, then refresh apt."""
    ctx.sys.omv.run_installer(ctx.sys.host.fetch(EXTRAS_URL))
    if not ctx.sys.apt.installed("openmediavault-omvextrasorg"):
        raise OmveError(E_VERIFY, "the omv-extras installer ended without installing it")
    ctx.sys.apt.update()


def _extras_docker_check(ctx: Ctx) -> Change | None:
    """omv-extras' own Docker repository is off (OMVE owns Docker's repository)."""
    if not ctx.sys.apt.installed("openmediavault-omvextrasorg"):
        return Change("turn off omv-extras' Docker repository (after omv-extras)")
    conf = ctx.sys.omv.confdb_read("conf.system.omvextras") or {}
    return Change("turn off omv-extras' Docker repository") if conf.get("docker") is True else None


def _extras_docker_apply(ctx: Ctx) -> None:
    """OmvExtras.set docker false, apply, apt update."""
    ctx.sys.omv.call("OmvExtras", "set", {"docker": False})
    ctx.sys.omv.apply_changes()
    ctx.sys.apt.update()


# --- 8-10 kernel ------------------------------------------------------------------------------
def pve_installed(ctx: Ctx) -> bool:
    """A proxmox-kernel-N package is installed."""
    return any(re.match(r"^proxmox-kernel-\d", p) for p in ctx.sys.apt.installed_matching("proxmox-kernel-*"))


def pve_version(ctx: Ctx) -> str:
    """Proxmox kernel series: the profile's, else omv-installproxmox's default."""
    ver = ctx.profile.server.kernel.pve_version
    if not ver:
        text = ctx.sys.files.read_text(INSTALLPROXMOX) or ""
        m = re.search(r'^\s*kernelversion="([0-9.]+)"', text, re.MULTILINE)
        ver = m.group(1) if m else ""
    if not PVE_VERSION.match(ver):
        raise OmveError(E_VERIFY, f"invalid Proxmox kernel version {ver!r}", "set kernel.pve_version")
    return ver


def _pve_check(ctx: Ctx) -> Change | None:
    """The running kernel is a Proxmox one."""
    if ctx.sys.host.kernel().endswith("-pve"):
        return None
    if pve_installed(ctx):
        return Change("reboot into the Proxmox kernel")
    return Change("install the Proxmox kernel, then reboot")


def _pve_apply(ctx: Ctx) -> None:
    """Install the Proxmox kernel if needed; always ends asking for a reboot."""
    if not pve_installed(ctx):
        ctx.sys.omv.tool("omv-installproxmox", pve_version(ctx))
        if not pve_installed(ctx):
            raise OmveError(E_VERIFY, "omv-installproxmox ended but no Proxmox kernel is installed")
    raise NeedsReboot("Proxmox kernel")


def debian_kernels(ctx: Ctx) -> list[str]:
    """Installed Debian kernel images and headers."""
    return ctx.sys.apt.installed_matching("linux-image-*", "linux-headers-*")


def _kernels_check(ctx: Ctx) -> Change | None:
    """No Debian kernel left."""
    pkgs = debian_kernels(ctx)
    return Change("remove Debian kernels: " + " ".join(pkgs)) if pkgs else None


def _kernels_apply(ctx: Ctx) -> None:
    """omv-removekernels, only while running the Proxmox kernel."""
    if not ctx.sys.host.kernel().endswith("-pve"):
        raise OmveError(
            E_VERIFY,
            "not running a Proxmox kernel: no kernel is removed",
            "reboot and pick the Proxmox kernel at boot",
        )
    ctx.sys.omv.tool("omv-removekernels")


# --- 11-12 ZFS --------------------------------------------------------------------------------
def _zfs_check(ctx: Ctx) -> Change | None:
    """OMV's ZFS plugin installed on the Proxmox kernel's ZFS (no DKMS), module loaded."""
    a = ctx.sys.apt
    if (
        a.installed("openmediavault-zfs")
        and not a.installed("zfs-dkms")
        and ctx.sys.host.exists("/sys/module/zfs")
    ):
        return None
    return Change("install openmediavault-zfs and load ZFS")


def _zfs_apply(ctx: Ctx) -> None:
    """apt install openmediavault-zfs; modprobe zfs; DKMS means the wrong kernel."""
    if not ctx.sys.apt.installed("openmediavault-zfs"):
        ctx.sys.apt.install("openmediavault-zfs")
    if ctx.sys.apt.installed("zfs-dkms"):
        raise OmveError(
            E_ZFS_DKMS,
            "zfs-dkms is installed: the ZFS plugin did not use the Proxmox kernel's ZFS",
            "check `uname -r` ends with -pve, then `apt-get remove zfs-dkms`",
        )
    ctx.sys.host.modprobe("zfs")


def arc_bytes(ctx: Ctx) -> int:
    """ZFS ARC limit: memory.arc_max_gib, else half the RAM (at least 1 GiB)."""
    gib = ctx.profile.server.memory.arc_max_gib
    if gib is None:
        gib = max(1, round(ctx.sys.host.mem_total() / 2 / GIB))
    return gib * GIB


def _arc_check(ctx: Ctx) -> Change | None:
    """modprobe option and live parameter both at the limit."""
    want = arc_bytes(ctx)
    text = f"options zfs zfs_arc_max={want}\n"
    if ctx.sys.files.read_text(ARC_CONF) == text and ctx.sys.host.read_sys(ARC_PARAM) == str(want):
        return None
    return Change(f"limit the ZFS cache (ARC) to {want // GIB} GiB")


def _arc_apply(ctx: Ctx) -> None:
    """Write the option (initramfs only when it changed) and set the live value."""
    want = arc_bytes(ctx)
    if ctx.sys.files.write_if_changed(ARC_CONF, f"options zfs zfs_arc_max={want}\n"):
        ctx.sys.host.update_initramfs()
    ctx.sys.host.write_sys(ARC_PARAM, str(want))


# --- 13 packages ------------------------------------------------------------------------------
def wanted_packages(ctx: Ctx) -> list[str]:
    """Tools + profile extras + hardware packages (microcode, video decoding)."""
    pkgs = list(TOOLS) + list(ctx.profile.server.extra_packages)
    cpu = ctx.sys.host.cpuinfo()
    if "AuthenticAMD" in cpu:
        pkgs.append("amd64-microcode")
    if "GenuineIntel" in cpu:
        pkgs.append("intel-microcode")
    gpus = ctx.sys.host.gpu_vendors()
    if "1002" in gpus:
        pkgs += ["mesa-va-drivers", "vainfo"]
    if "8086" in gpus:
        pkgs += ["intel-media-va-driver", "vainfo"]
    return list(dict.fromkeys(pkgs))


def missing_packages(ctx: Ctx) -> list[str]:
    """Wanted packages not installed but available (the unavailable ones are warned about)."""
    missing = [p for p in wanted_packages(ctx) if not ctx.sys.apt.installed(p)]
    out = []
    for p in missing:
        if ctx.sys.apt.available(p):
            out.append(p)
        else:
            warn_once(ctx, f"{p} is not in the repositories: skipped")
    return out


def _packages_check(ctx: Ctx) -> Change | None:
    """Every available wanted package installed."""
    missing = missing_packages(ctx)
    return Change("install " + " ".join(missing)) if missing else None


def _packages_apply(ctx: Ctx) -> None:
    """apt install the missing ones."""
    ctx.sys.apt.install(*missing_packages(ctx))


# --- 14 zram ----------------------------------------------------------------------------------
def _zram_check(ctx: Ctx) -> Change | None:
    """zram swap configured and swapping."""
    ok = (
        ctx.sys.apt.installed("systemd-zram-generator")
        and ctx.sys.files.read_text(ZRAM_CONF) == ZRAM_TEXT
        and "/dev/zram0" in (ctx.sys.host.read_sys("/proc/swaps") or "")
    )
    return None if ok else Change("compressed swap in RAM (zram, half the RAM)")


def _zram_apply(ctx: Ctx) -> None:
    """Install, write the config, restart zram cleanly (0.18's race-free order)."""
    s = ctx.sys.systemd
    if not ctx.sys.apt.installed("systemd-zram-generator"):
        ctx.sys.apt.install("systemd-zram-generator")
    ctx.sys.files.write_if_changed(ZRAM_CONF, ZRAM_TEXT)
    s.daemon_reload()
    s.stop("dev-zram0.swap", check=False)
    s.stop("systemd-zram-setup@zram0.service", check=False)
    s.reset_failed("systemd-zram-setup@zram0.service")
    if ctx.sys.host.exists("/sys/block/zram0") and "/dev/zram0" not in (
        ctx.sys.host.read_sys("/proc/swaps") or ""
    ):
        ctx.sys.host.write_sys("/sys/block/zram0/reset", "1")
    s.start("systemd-zram-setup@zram0.service")
    s.start("dev-zram0.swap")


# --- 15 writecache ----------------------------------------------------------------------------
def writecache_wanted(ctx: Ctx) -> bool:
    """system.writecache (true = OMV's writecache plugin on)."""
    return ctx.profile.server.system.writecache


def _conf_hash(conf: dict) -> str:
    """sha256 of a config object (sorted keys)."""
    return hashlib.sha256(json.dumps(conf, sort_keys=True).encode()).hexdigest()


def _writecache_target(ctx: Ctx) -> dict | None:
    """The writecache config wanted, or None when the plugin is not installed and not wanted."""
    on = writecache_wanted(ctx)
    if not on and not ctx.sys.apt.installed("openmediavault-writecache"):
        return None
    conf = (
        ctx.sys.omv.confdb_read(WRITECACHE) if ctx.sys.apt.installed("openmediavault-writecache") else {}
    ) or {}
    return conf | {"enable": on, **({"flush_daily": True} if on else {})}


def _writecache_check(ctx: Ctx) -> Change | None:
    """Plugin state, stored config and the applied config all as wanted."""
    on = writecache_wanted(ctx)
    if not ctx.sys.apt.installed("openmediavault-writecache"):
        return Change("writecache on (logs in RAM, flushed daily)") if on else None
    conf = ctx.sys.omv.confdb_read(WRITECACHE) or {}
    target = _writecache_target(ctx)
    if conf == target and ctx.state.get("writecache_applied") == _conf_hash(conf):
        return None
    return Change("writecache " + ("on (logs in RAM, flushed daily)" if on else "off"))


def _writecache_apply(ctx: Ctx) -> None:
    """Install if wanted, store the config, deploy it, remember what was applied."""
    if writecache_wanted(ctx) and not ctx.sys.apt.installed("openmediavault-writecache"):
        ctx.sys.apt.install("openmediavault-writecache")
    target = _writecache_target(ctx)
    if target is None:
        return
    if (ctx.sys.omv.confdb_read(WRITECACHE) or {}) != target:
        ctx.sys.omv.confdb_update(WRITECACHE, target)
    ctx.sys.omv.deploy("writecache")
    ctx.state.put("writecache_applied", _conf_hash(target))
    warn_once(ctx, "writecache changed: a reboot is advised when the run ends")


# --- 16-19 system disk care -------------------------------------------------------------------
def fstab_lines(ctx: Ctx) -> list[str]:
    """Lines of /etc/fstab."""
    return (ctx.sys.files.read_text(FSTAB) or "").splitlines()


def _swap_sources(parts: list[dict]) -> set[str]:
    """Every fstab spelling of the system disk's swap partitions."""
    out = set()
    for p in parts:
        out.add(p["path"])
        if p["uuid"]:
            out |= {f"UUID={p['uuid']}", f"/dev/disk/by-uuid/{p['uuid']}"}
    return out


def _swap_state(ctx: Ctx) -> tuple[str, list[dict], list[str]]:
    """System disk, its swap partitions, and what is still not done."""
    d = ctx.sys.disks
    disk = d.system_disk()
    parts = d.swap_partitions(disk)
    todo = []
    active = set(d.active_swaps())
    if any(p["path"] in active for p in parts):
        todo.append("swapoff")
    sources = _swap_sources(parts)
    if any(
        not ln.lstrip().startswith("#") and ln.split()[:1] and ln.split()[0] in sources
        for ln in fstab_lines(ctx)
    ):
        todo.append("fstab")
    if parts and d.pttype(disk) == "gpt":
        for p in parts:
            if "GUID:63" not in d.part_attrs(disk, p["partn"]):
                todo.append(f"gpt-attr-{p['partn']}")
    if parts and ctx.sys.files.read_text(RESUME) != "RESUME=none\n":
        todo.append("resume")
    return disk, parts, todo


def _swap_check(ctx: Ctx) -> Change | None:
    """No swap on the system disk (zram replaces it); the partition is kept."""
    _, _, todo = _swap_state(ctx)
    return Change("turn off swap on the system disk (" + ", ".join(todo) + ")") if todo else None


def _swap_apply(ctx: Ctx) -> None:
    """swapoff, comment fstab, GPT attribute 63 (no auto-mount), RESUME=none."""
    d, f = ctx.sys.disks, ctx.sys.files
    disk, parts, todo = _swap_state(ctx)
    active = set(d.active_swaps())
    for p in parts:
        if p["path"] in active:
            d.swapoff(p["path"])
    if "fstab" in todo:
        sources = _swap_sources(parts)
        lines = [
            f"{SWAP_MARK}\n# {ln}"
            if not ln.lstrip().startswith("#") and ln.split()[:1] and ln.split()[0] in sources
            else ln
            for ln in fstab_lines(ctx)
        ]
        _backup_fstab(ctx)
        f.write_if_changed(FSTAB, "\n".join(lines) + "\n")
        ctx.sys.systemd.daemon_reload()
    for p in parts:
        if f"gpt-attr-{p['partn']}" in todo:
            attrs = d.part_attrs(disk, p["partn"])
            d.set_part_attrs(disk, p["partn"], ",".join(a for a in (attrs.replace(" ", ","), "GUID:63") if a))
    if "resume" in todo:
        f.ensure_dir(str(Path(RESUME).parent))
        f.write_if_changed(RESUME, "RESUME=none\n")
        ctx.sys.host.update_initramfs()


def _backup_fstab(ctx: Ctx) -> None:
    """Keep the original fstab once."""
    f = ctx.sys.files
    if f.read_text(FSTAB_BAK) is None:
        f.write_if_changed(FSTAB_BAK, f.read_text(FSTAB) or "")


def _root_line(ctx: Ctx) -> int | None:
    """Index of the fstab line that mounts /."""
    for i, ln in enumerate(fstab_lines(ctx)):
        fields = ln.split()
        if len(fields) >= 4 and not fields[0].startswith("#") and fields[1] == "/":
            return i
    return None


def _noatime_check(ctx: Ctx) -> Change | None:
    """/ is mounted with noatime (fstab)."""
    i = _root_line(ctx)
    if i is None or "noatime" in fstab_lines(ctx)[i].split()[3].split(","):
        return None
    return Change("mount / with noatime (fewer writes)")


def _noatime_apply(ctx: Ctx) -> None:
    """Add noatime to /'s options, reload, remount."""
    lines = fstab_lines(ctx)
    i = _root_line(ctx)
    if i is None:
        return
    fields = re.split(r"(\s+)", lines[i])  # keep the spacing
    fields[6] = "noatime," + fields[6]
    lines[i] = "".join(fields)
    _backup_fstab(ctx)
    ctx.sys.files.write_if_changed(FSTAB, "\n".join(lines) + "\n")
    ctx.sys.systemd.daemon_reload()
    ctx.sys.host.run_tool(["mount", "-o", "remount,noatime", "/"])


def _efi_check(ctx: Ctx) -> Change | None:
    """GRUB also installed at the removable EFI path (a copy of the disk boots anywhere)."""
    if not ctx.sys.host.efi_boot():
        warn_once(ctx, "BIOS boot: the removable EFI path does not apply")
        return None
    debconf = ctx.sys.host.debconf_get("grub-efi-amd64")
    if "force_efi_extra_removable: true" in debconf and ctx.sys.host.exists(EFI_REMOVABLE):
        return None
    return Change("install GRUB at the removable EFI path too")


def _efi_apply(ctx: Ctx) -> None:
    """Preseed debconf and reconfigure grub-efi-amd64."""
    ctx.sys.host.debconf_set(EFI_DEBCONF)
    ctx.sys.host.run_tool(["dpkg-reconfigure", "-f", "noninteractive", "grub-efi-amd64"])


def _restart_journald(ctx: Ctx) -> None:
    """Restart journald to use the new limits."""
    ctx.sys.systemd.restart("systemd-journald")


def steps(ctx: Ctx) -> Iterator[Step]:
    """The base steps in order; everything after the kernel step needs the Proxmox kernel running."""
    yield file_step("base.apt-conf", "apt waits for locks and retries downloads", APT_CONF, APT_CONF_TEXT)
    yield Step("base.self-install", f"omve {VERSION} installed", _self_check, _self_apply, idle=False)
    yield Step("base.omv-pending", "OMV changes applied", _pending_check, lambda c: c.sys.omv.apply_changes())
    yield once_step(
        "base.upgrade",
        "system updated once",
        "update the system (omv-upgrade)",
        lambda c: c.sys.apt.upgrade(),
    )
    yield Step(
        "base.omv-extras",
        "omv-extras installed",
        lambda c: (
            None if c.sys.apt.installed("openmediavault-omvextrasorg") else Change("install omv-extras")
        ),
        _extras_apply,
    )
    yield Step(
        "base.omv-extras-docker-off",
        "omv-extras Docker repository off",
        _extras_docker_check,
        _extras_docker_apply,
    )
    yield pkg_step("base.kernel-plugin", "OMV kernel plugin", "openmediavault-kernel")
    yield Step("base.pve-kernel", "Proxmox kernel running", _pve_check, _pve_apply)
    yield once_step(
        "base.upgrade-pve",
        "system updated with the Proxmox repository",
        "update the system with the Proxmox repository (omv-upgrade)",
        lambda c: c.sys.apt.upgrade(),
    )
    yield Step("base.debian-kernels", "no Debian kernels left", _kernels_check, _kernels_apply)
    yield Step("base.zfs", "ZFS ready", _zfs_check, _zfs_apply)
    yield Step("base.arc", "ZFS cache limit", _arc_check, _arc_apply, idle=False)
    yield Step("base.packages", "tools installed", _packages_check, _packages_apply)
    yield Step("base.zram", "zram swap", _zram_check, _zram_apply)
    yield Step("base.writecache", "writecache as wanted", _writecache_check, _writecache_apply)
    if ctx.profile.server.system.care:
        yield Step("base.care.swap", "no swap on the system disk", _swap_check, _swap_apply, idle=False)
        yield Step("base.care.noatime", "/ mounted with noatime", _noatime_check, _noatime_apply, idle=False)
        yield file_step(
            "base.care.journald", "journal size limited", JOURNALD, JOURNALD_TEXT, _restart_journald
        )
        yield Step("base.care.efi", "removable EFI boot path", _efi_check, _efi_apply)


BLOCK = Block("base", "Base system", steps)
