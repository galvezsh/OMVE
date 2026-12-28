"""Disks: by-id names, the system disk, partitions and swap (F4/F5 add disk states and labels)."""

import json
import os
import re
from pathlib import Path

from omve.errors import OmveError
from omve.storage_map import Found
from omve.system import proc

BY_ID = Path("/dev/disk/by-id")


def by_id(name: str) -> str | None:
    """Kernel device (/dev/sdX, /dev/nvmeXnY) behind a /dev/disk/by-id name, or None if missing."""
    if not name or "/" in name or name.startswith("."):
        raise ValueError(f"not a by-id name: {name!r}")
    link = BY_ID / name
    return os.path.realpath(link) if link.exists() else None


def _lsblk(*args: str) -> list[dict]:
    """lsblk -J output as a flat list of devices (children included, with 'parent')."""
    out = proc.run(["lsblk", "-J", "-b", *args], quiet=True).out
    flat: list[dict] = []

    def walk(devs: list[dict], parent: str | None) -> None:
        """Flatten the device tree."""
        for d in devs:
            d["parent"] = parent
            flat.append(d)
            walk(d.get("children") or [], d.get("path"))

    walk(json.loads(out).get("blockdevices") or [], None)
    return flat


def parent_disk(dev: str) -> str:
    """The whole disk holding a partition or device-mapper device (/dev/sda2 -> /dev/sda)."""
    out = proc.run(["lsblk", "-nso", "PATH,TYPE", dev], quiet=True).out.split("\n")
    disks = [line.split()[0] for line in out if line.split()[1:2] == ["disk"]]
    if not disks:
        raise ValueError(f"no disk found under {dev}")
    return disks[0]


def system_disk() -> str:
    """The disk the root filesystem lives on (/dev/sda...)."""
    src = proc.run(["findmnt", "-nvo", "SOURCE", "/"], quiet=True).out.strip()
    return parent_disk(src)


def transport(disk: str) -> str:
    """Transport of a disk (usb, sata, nvme, virtio... or "" when unknown)."""
    return proc.run(["lsblk", "-dno", "TRAN", disk], quiet=True).out.strip()


def model(disk: str) -> str:
    """Model of a disk (may be empty)."""
    return proc.run(["lsblk", "-dno", "MODEL", disk], quiet=True).out.strip()


def swap_partitions(disk: str) -> list[dict]:
    """Swap partitions of a disk: {path, uuid, partn} (active or not)."""
    devs = _lsblk("-o", "PATH,TYPE,FSTYPE,UUID,PARTN", disk)
    return [
        {"path": d["path"], "uuid": d.get("uuid") or "", "partn": d.get("partn")}
        for d in devs
        if d.get("type") == "part" and d.get("fstype") == "swap"
    ]


def active_swaps() -> list[str]:
    """Kernel devices swapping now (/proc/swaps, resolved)."""
    lines = Path("/proc/swaps").read_text().splitlines()[1:]
    return [os.path.realpath(line.split()[0]) for line in lines if line.strip()]


def swapoff(dev: str) -> None:
    """Stop swapping on a device."""
    proc.run(["swapoff", dev])


def part_attrs(disk: str, partn: int) -> str:
    """GPT attribute string of a partition (sfdisk --part-attrs), "" when none."""
    return proc.run(["sfdisk", "--part-attrs", disk, str(partn)], quiet=True).out.strip()


def set_part_attrs(disk: str, partn: int, attrs: str) -> None:
    """Set the GPT attribute string of a partition."""
    proc.run(["sfdisk", "--part-attrs", disk, str(partn), attrs])


def pttype(disk: str) -> str:
    """Partition table type of a disk (gpt, dos, or "")."""
    return proc.run(["lsblk", "-dno", "PTTYPE", disk], quiet=True).out.strip()


def is_mountpoint(path: str) -> bool:
    """True when something is mounted on path."""
    return proc.run(["mountpoint", "-q", path], check=False, quiet=True).rc == 0


def state(name: str, zpool_status: str) -> str:
    """free | data | busy | missing for a by-id disk (zpool_status = `zpool status -P` of all pools)."""
    dev = by_id(name)
    if dev is None:
        return "missing"
    if f"/dev/disk/by-id/{name}" in zpool_status or dev in pool_member_disks(zpool_status):
        return "busy"
    lines = proc.run(["lsblk", "-nro", "PATH,MOUNTPOINT", dev], quiet=True).out.splitlines()
    if any(len(ln.split()) > 1 for ln in lines) or parent_disk(dev) == system_disk():
        return "busy"
    if len(lines) > 1:
        return "data"
    sigs = proc.run(["wipefs", "-n", "--noheadings", dev], check=False, quiet=True).out.strip()
    return "data" if sigs else "free"


def pool_member_disks(zpool_status: str) -> set[str]:
    """Whole disks behind every device of `zpool status -P`, whatever alias the pool uses
    (by-id, wwn-, /dev/sdX, a partition): a pool member is never taken for a free disk."""
    out = set()
    for path in re.findall(r"(?m)^\s+(/dev/\S+)", zpool_status):
        real = os.path.realpath(path)
        if not os.path.exists(real):
            continue
        try:
            out.add(parent_disk(real))
        except (ValueError, IndexError):
            out.add(real)
    return out


def _clear_signatures(dev: str) -> None:
    """Forget what a disk or partition held. A ZFS member keeps 4 labels, two of them past the area
    mkfs overwrites: they are cleared first, or blkid would later see two filesystems (= none)."""
    proc.run(["zpool", "labelclear", "-f", dev], check=False)  # fails when there is no ZFS label
    proc.run(["wipefs", "-a", dev])


def wipe(name: str) -> None:
    """Clear a whole disk and its partitions (only after a typed confirmation)."""
    dev = by_id(name)
    if dev is None:
        raise ValueError(f"disk {name} missing")
    parts = proc.run(["lsblk", "-nro", "PATH", dev], quiet=True).out.split()
    for p in reversed(parts):
        _clear_signatures(p)


def chattr_immutable(path: str, on: bool = True) -> None:
    """chattr +i / -i on a folder."""
    proc.run(["chattr", "+i" if on else "-i", path])


def immutable(path: str) -> bool:
    """True when lsattr -d shows the i flag."""
    r = proc.run(["lsattr", "-d", path], check=False, quiet=True)
    return r.rc == 0 and "i" in r.out.split()[0] if r.out else False


def blkid(dev: str, tag: str) -> str:
    """One blkid value (TYPE, LABEL, UUID) of a device, "" when none."""
    r = proc.run(["blkid", "-o", "value", "-s", tag, dev], check=False, quiet=True)
    return r.out.strip() if r.rc == 0 else ""


def place_of(path: str) -> Found | None:
    """What holds a path (findmnt -T): storage_map.Found, or None when the path does not exist."""
    if not os.path.exists(path):
        return None
    r = proc.run(["findmnt", "-n", "-o", "SOURCE,FSTYPE", "-T", path], check=False, quiet=True)
    parts = r.out.split()
    if r.rc != 0 or len(parts) < 2:
        return None
    source, fstype = re.sub(r"\[.*\]$", "", parts[0]), parts[1]
    if not source.startswith("/dev/"):
        return Found(source, fstype, "", "")
    try:
        disk = parent_disk(source)
    except (ValueError, OmveError):
        disk = ""
    return Found(source, fstype, disk, blkid(source, "LABEL"))


def size(dev: str) -> int:
    """Size of a block device in bytes."""
    return int(proc.run(["blockdev", "--getsize64", dev], quiet=True).out.strip())


def labels() -> list[str]:
    """Every filesystem label on the machine."""
    r = proc.run(["blkid", "-o", "value", "-s", "LABEL"], check=False, quiet=True)
    return r.out.split()


def prepare_xfs(name: str, label: str, uuid: str | None = None) -> None:
    """One GPT partition with one XFS labelled `label` on a by-id disk (only after a confirmation);
    uuid: the filesystem takes this UUID (a disk that replaces another one)."""
    import time

    dev = by_id(name)
    if dev is None:
        raise ValueError(f"disk {name} missing")
    wipe(name)
    proc.run(["sgdisk", "--zap-all", dev])
    proc.run(["sgdisk", "-o", "-n", "1:0:0", "-t", "1:8300", "-c", f"1:{label}", dev])
    proc.run(["partprobe", dev], check=False)
    proc.run(["udevadm", "settle"], check=False)
    part = f"/dev/disk/by-id/{name}-part1"
    for _ in range(20):
        if os.path.exists(part):
            break
        time.sleep(1)
    else:
        raise ValueError(f"{part} did not appear after partitioning")
    _clear_signatures(part)  # an older partition at the same place may have left its own
    ident = ["-m", f"uuid={uuid}"] if uuid else []
    proc.run(["mkfs.xfs", "-f", "-q", *ident, "-L", label, part], timeout=1800)
    proc.run(["udevadm", "settle"], check=False)


def snapraid_fix(conf: str, name: str, logfile: str) -> bool:
    """Fill one SnapRAID disk (its name, or parity / 2-parity) from the others; False when something
    could not be rebuilt. A new run goes on where a cut one stopped."""
    argv = ["snapraid", "-c", conf, "-d", name, "-l", logfile, "fix"]
    return proc.run(argv, check=False, timeout=14 * 86400).rc == 0


def rotational(dev: str) -> bool:
    """True for a spinning disk (/sys/block/<dev>/queue/rotational = 1)."""
    name = os.path.basename(dev)
    try:
        with open(f"/sys/block/{name}/queue/rotational") as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def has_apm(dev: str) -> bool:
    """True when the disk supports APM (smartctl -g apm), so hdparm can spin it down."""
    out = proc.run(["smartctl", "-g", "apm", dev], check=False, quiet=True).out
    return "APM level is" in out or "APM feature is:   Disabled" in out or "APM feature is: Disabled" in out


def resolve(path: str) -> str:
    """The kernel device behind any /dev path or link (/dev/disk/by-id/... -> /dev/sda)."""
    return os.path.realpath(path)
