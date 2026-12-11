"""The host itself: boot id, reboot, root check, journal events for SpyTower."""

import json
import os
from pathlib import Path

from omve.system import proc

BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def boot_id() -> str:
    """Id of the current boot (changes at every reboot)."""
    return BOOT_ID.read_text().strip()


def reboot() -> None:
    """Ask systemd to reboot now."""
    proc.run(["systemctl", "reboot"])


def is_root() -> bool:
    """True when running as root."""
    return os.geteuid() == 0


def journal_event(event: str, obj: str, value: dict[str, str], message: str, ident: str = "omve") -> None:
    """Write a structured journal entry (OMVE_EVENT/OMVE_OBJ/OMVE_V) read by SpyTower Eventos."""
    fields = {
        "MESSAGE": message,
        "SYSLOG_IDENTIFIER": ident,
        "OMVE_EVENT": event,
        "OMVE_OBJ": obj,
        "OMVE_V": json.dumps(value, separators=(",", ":")),
    }
    text = "".join(f"{k}={v.replace(chr(10), ' ')}\n" for k, v in fields.items())
    proc.run(["logger", "--journald"], input=text, check=False)


def os_release() -> dict[str, str]:
    """Fields of /etc/os-release (quotes removed)."""
    out: dict[str, str] = {}
    for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip()] = value.strip().strip('"')
    return out


def dpkg_arch() -> str:
    """Debian architecture (amd64, arm64...)."""
    return proc.run(["dpkg", "--print-architecture"], quiet=True).out.strip()


def kernel() -> str:
    """Release of the running kernel (uname -r)."""
    return os.uname().release


def cpuinfo() -> str:
    """Text of /proc/cpuinfo."""
    return Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")


def mem_total() -> int:
    """Total RAM in bytes (MemTotal of /proc/meminfo)."""
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) * 1024
    raise ValueError("MemTotal missing from /proc/meminfo")


def exists(path: str) -> bool:
    """True when the path exists (a file, a directory or a device)."""
    return Path(path).exists()


def efi_boot() -> bool:
    """True when the machine booted with UEFI."""
    return Path("/sys/firmware/efi").is_dir()


def url_ok(url: str, timeout: float = 10) -> bool:
    """True when an HTTP(S) GET of the URL answers 2xx/3xx within the timeout."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "omve"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URLs
            return 200 <= resp.status < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


def fetch(url: str, timeout: float = 60) -> bytes:
    """Download a URL into memory (E-CMD on failure: network problems are retried)."""
    import urllib.error
    import urllib.request

    from omve.errors import CommandError, Transient

    req = urllib.request.Request(url, headers={"User-Agent": "omve"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URLs
            return resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise Transient(CommandError(["download", url], 1, str(exc))) from None


def gpu_vendors() -> set[str]:
    """PCI vendor ids ("1002", "8086", "10de"...) of the VGA/display/3D devices (lspci -nn)."""
    import re

    out = proc.run(["lspci", "-nn"], check=False, quiet=True).out
    found = set()
    for line in out.splitlines():
        if re.search(r"vga|display|3d controller", line, re.IGNORECASE):
            m = re.search(r"\[([0-9a-f]{4}):[0-9a-f]{4}\]", line)
            if m:
                found.add(m.group(1))
    return found


def read_sys(path: str) -> str | None:
    """A kernel parameter or sysfs value (stripped), or None when missing."""
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def write_sys(path: str, value: str) -> None:
    """Write a value to a sysfs/procfs file."""
    Path(path).write_text(value + "\n")


def run_tool(argv: list[str], timeout: float = 3600, input: str | None = None) -> str:
    """Run one of the system tools a block needs (no shell); returns stdout."""
    return proc.run(argv, timeout=timeout, input=input).out


def update_initramfs() -> None:
    """Rebuild the initramfs of every installed kernel."""
    proc.run(["update-initramfs", "-u", "-k", "all"], timeout=1800)


def modprobe(module: str) -> None:
    """Load a kernel module."""
    proc.run(["modprobe", module])


def debconf_get(package: str) -> str:
    """debconf-show <package> output (empty when the package has no questions)."""
    return proc.run(["debconf-show", package], check=False, quiet=True).out


def debconf_set(line: str) -> None:
    """Preseed one debconf answer ("<pkg> <question> <type> <value>")."""
    proc.run(["debconf-set-selections"], input=line + "\n")


def mail_queue_empty() -> bool:
    """True when postfix has nothing waiting (postqueue -p ends with "Mail queue is empty")."""

    out = proc.run(["postqueue", "-p"], check=False, quiet=True).out.strip()
    return out.endswith("Mail queue is empty")


def sleep(seconds: float) -> None:
    """Wait (a function here so tests do not wait)."""
    import time

    time.sleep(seconds)
