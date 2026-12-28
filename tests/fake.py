"""FakeSys: every system adapter replaced by an in-memory fake that records its calls.

A FakeWorld holds the machine (packages, files, OMV config, kernel, disks...); each adapter is an
Adapter whose functions read or change that world. Reads are not recorded; actions are recorded
in `calls` as "adapter.function arg1 arg2". Tests change the world or override a function.
"""

import fnmatch
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

NEW_UUID = "fa4b1c66-ef79-11e5-87a0-0002b3a176b4"
FRESH_PKGS = {"openmediavault", "linux-image-amd64", "linux-image-6.12.0-1-amd64", "linux-headers-amd64"}


ROOT_MNTENT = "79684322-3eac-11ea-a974-63a080abab18"  # OMV's entry for `/`

@dataclass
class FakeWorld:
    """A fresh OMV 8 machine (as the VM snapshot omv8-clean) unless a test changes it."""

    pkgs: set[str] = field(default_factory=lambda: set(FRESH_PKGS))
    versions: dict[str, str] = field(default_factory=lambda: {"openmediavault": "8.1.3-1"})
    unavailable: set[str] = field(default_factory=set)
    files: dict[str, str] = field(default_factory=dict)
    trees: dict[str, dict[str, str]] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)
    paths: set[str] = field(default_factory=lambda: {"/dev/kvm"})
    sysfs: dict[str, str] = field(default_factory=lambda: {"/proc/swaps": "Filename Type Size Used Priority"})
    kernel: str = "6.12.0-1-amd64"
    docker_key_fprs: list[str] = field(default_factory=lambda: ["9DC858229FC7DD38854AE2D88D81803C0EBFCD88"])
    docker_group: list[str] = field(default_factory=list)
    docker_security: str = (
        '["name=apparmor","name=seccomp,profile=builtin","name=no-new-privileges","name=cgroupns"]'
    )
    docker_running: int = 0
    projects: dict[str, dict] = field(default_factory=dict)
    vpools: dict[str, dict[str, str]] = field(default_factory=dict)
    borg_repos: dict[str, str] = field(default_factory=dict)  # repo -> passphrase
    free: int = 4 * 1024**4  # project -> {config, containers}
    os: dict[str, str] = field(default_factory=lambda: {"ID": "debian", "VERSION_ID": "13"})
    arch: str = "amd64"
    cpu: str = "vendor_id : GenuineIntel\nflags : fpu vmx sse\n"
    mem: int = 8 * 1024**3
    efi: bool = True
    debconf: dict[str, str] = field(default_factory=dict)
    gpus: set[str] = field(default_factory=set)
    offline: set[str] = field(default_factory=set)
    dirty: bool = True
    confdb: dict[str, Any] = field(
        default_factory=lambda: {
            "conf.system.omvextras": {"docker": True},
            # A fresh OMV has a hidden entry for `/` (fixed uuid).
            "conf.system.filesystem.mountpoint": [
                {"uuid": ROOT_MNTENT, "fsname": "/dev/disk/by-uuid/root-fs", "dir": "/", "hidden": True}
            ],
        }
    )
    system_disk: str = "/dev/sda"
    apm: set[str] = field(default_factory=set)
    transports: dict[str, str] = field(default_factory=lambda: {"/dev/sda": "sata"})
    byid: dict[str, str] = field(default_factory=dict)
    swaps: list[dict] = field(default_factory=list)
    attrs: dict[str, str] = field(default_factory=dict)
    units: set[str] = field(default_factory=set)
    users: dict[str, dict] = field(
        default_factory=lambda: {
            "admin": {
                "uid": 998,
                "gid": 100,
                "shell": "/usr/sbin/nologin",
                "groups": set(),
                "locked": False,
                "keys": [],
            }
        }
    )
    groups: dict[str, int] = field(
        default_factory=lambda: {"users": 100, "sudo": 27, "_ssh": 101, "admin": 998}
    )
    homes: dict[str, int] = field(default_factory=dict)
    samba: dict[str, bool] = field(default_factory=dict)
    samba_policy: dict[str, int] | None = field(
        default_factory=lambda: {"bad lockout attempt": 0, "lockout duration": 30, "reset count minutes": 30}
    )
    nopasswd: list[str] = field(default_factory=list)
    ssh: dict[str, Any] = field(
        default_factory=lambda: {
            "enable": True,
            "port": 22,
            "passwordauthentication": True,
            "pubkeyauthentication": True,
            "permitrootlogin": False,
            "tcpforwarding": False,
            "compression": False,
            "extraoptions": "",
        }
    )
    ssh_applied: dict[str, Any] = field(default_factory=dict)
    pools: dict[str, dict] = field(default_factory=dict)
    importable: dict[str, dict] = field(default_factory=dict)
    datasets: dict[str, dict] = field(default_factory=dict)
    disk_state: dict[str, str] = field(default_factory=dict)
    mounts: set[str] = field(default_factory=set)
    places: dict[str, Any] = field(default_factory=dict)  # path -> storage_map.Found (else absent)
    immutable: set[str] = field(default_factory=set)
    dirs: dict[str, str] = field(default_factory=dict)
    owners: dict[str, tuple[str, str, int]] = field(default_factory=dict)
    acls: set[tuple[str, str]] = field(default_factory=set)
    xfs: dict[str, dict] = field(default_factory=dict)  # byid -> {label, uuid}
    fix_ok: bool = True  # snapraid fix rebuilds everything
    pending: list[tuple[str, str]] = field(default_factory=list)
    sizes: dict[str, int] = field(default_factory=dict)
    xattrs: dict[str, dict[str, str]] = field(default_factory=dict)
    smb: dict[str, Any] = field(default_factory=lambda: {"enable": False, "loglevel": 0, "extraoptions": ""})


class Adapter:
    """One fake adapter: functions from a dict; names in `reads` are not recorded."""

    def __init__(
        self, name: str, calls: list[str], impl: dict[str, Callable[..., Any]], reads: set[str]
    ) -> None:
        """Keep the functions and the shared call list."""
        self._name, self._calls, self._impl, self._reads = name, calls, impl, reads

    def __getattr__(self, attr: str) -> Callable[..., Any]:
        """The fake function (unknown names fail like a typo would on the real module)."""
        if attr.startswith("_") or attr not in self._impl:
            raise AttributeError(f"fake {self._name} has no {attr}")
        fn = self._impl[attr]

        def call(*args: Any, **kw: Any) -> Any:
            """Record actions, then run the fake."""
            if attr not in self._reads:
                shown = " ".join(str(a) for a in args)
                self._calls.append(f"{self._name}.{attr} {shown}".strip())
            return fn(*args, **kw)

        return call

    def override(self, attr: str, fn: Callable[..., Any]) -> None:
        """Replace one function (scripted failures, odd answers)."""
        self._impl[attr] = fn


def _apt(w: FakeWorld) -> tuple[dict, set[str]]:
    """apt on the world's package set."""

    def install(*pkgs: str) -> None:
        """Install packages; OMV's ZFS plugin brings its ZFS bits."""
        w.pkgs.update(pkgs)

    def matching(*pats: str) -> list[str]:
        """Installed names matching dpkg-query patterns."""
        return sorted(p for p in w.pkgs if any(fnmatch.fnmatch(p, pat) for pat in pats))

    def install_file(deb: str) -> None:
        """Install a built .deb (name_version_all.deb)."""
        name, ver = deb.rsplit("/", 1)[1].split("_")[:2]
        w.pkgs.add(name)
        w.versions[name] = ver

    impl = {
        "installed": lambda p: p in w.pkgs,
        "version": lambda p: w.versions.get(p) if p in w.pkgs else None,
        "build_deb": lambda src, out: (
            f"{out}/{src.rsplit('/', 1)[1]}_{w.versions.get('plugin', '0')}_all.deb"
        ),
        "install_file": install_file,
        "available": lambda p: p not in w.unavailable,
        "installed_matching": matching,
        "install": install,
        "remove": lambda *p: w.pkgs.difference_update(p),
        "update": lambda: None,
        "upgrade": lambda: None,
    }
    return impl, {"installed", "version", "available", "installed_matching"}


def _files(w: FakeWorld) -> tuple[dict, set[str]]:
    """files on the world's file dict."""

    def write(path: str, content: str, **kw: Any) -> bool:
        """Write; True when the content changed."""
        path = str(path)
        want = (kw.get("owner", "root"), kw.get("group", "root"), kw.get("mode", 0o644))
        changed = w.files.get(path) != content or w.owners.get(path, want) != want
        w.files[path] = content
        w.owners[path] = want
        return changed

    def list_files(root: str) -> list[str]:
        """Real files (profile folders are real temp copies), else world files under root."""
        from pathlib import Path

        base = Path(root)
        if base.is_dir():
            return sorted(str(x.relative_to(base)) for x in base.rglob("*") if x.is_file())
        pre = str(root).rstrip("/") + "/"
        return sorted(k[len(pre) :] for k in w.files if k.startswith(pre))

    def read_bytes(path: str) -> bytes | None:
        """World file (as bytes), else a real file, else None."""
        from pathlib import Path

        v = w.files.get(str(path))
        if v is not None:
            return v if isinstance(v, bytes) else v.encode()
        real = Path(path)
        return real.read_bytes() if real.is_file() else None

    def symlink(target: str, link: str) -> bool:
        """Point a link."""
        changed = w.links.get(str(link)) != target
        w.links[str(link)] = target
        return changed

    def sync(src: Any, dst: Any, items: Any, exec_files: Any = ()) -> None:
        """Copy a tree."""
        w.trees[str(dst)] = dict(w.trees.get(str(src), {}))

    impl = {
        "read_text": lambda p: w.files.get(str(p)),
        "write_if_changed": write,
        "json_write_if_changed": lambda p, obj, **kw: write(
            p, json.dumps(obj, indent=2, sort_keys=True) + "\n", **kw
        ),
        "tree_digest": lambda root, items: dict(w.trees.get(str(root), {})),
        "sync_tree": sync,
        "symlink": symlink,
        "readlink": lambda p: w.links.get(str(p)),
        "owner_mode": lambda p: (
            w.owners.get(str(p))
            if str(p) in w.owners or str(p) in w.dirs
            else (("root", "root", 0o644) if str(p) in w.files else None)
        ),
        "set_owner_mode": lambda p, u, g, m: w.owners.__setitem__(str(p), (u, g, m)),
        "has_group_acl": lambda p, g: (str(p), g) in w.acls,
        "set_group_acl": lambda p, g: w.acls.add((str(p), g)),
        "fix_tree": lambda *a: None,
        "remove": lambda p: w.files.pop(str(p), None),
        "is_empty_dir": lambda p: None if str(p) not in w.dirs else w.dirs[str(p)] == "empty",
        "files_inside": lambda p: w.dirs.get(str(p)) == "files",
        "remove_empty_tree": lambda p: w.dirs.__setitem__(str(p), "empty"),
        "list_files": list_files,
        "free_bytes": lambda p: w.free,
        "read_bytes": read_bytes,
        "xattr_get": lambda p, n: w.xattrs.get(p, {}).get(n) if p in w.xattrs else None,
        "xattr_set": lambda p, n, v: w.xattrs[p].__setitem__(
            "user.mergerfs.srcmounts" if n == "user.mergerfs.branches" else n, v
        ),
    }

    def ensure_dir(path: Any, *a: Any, **kw: Any) -> bool:
        """mkdir (an existing folder keeps its content)."""
        new = str(path) not in w.dirs
        w.dirs.setdefault(str(path), "empty")
        w.owners.setdefault(str(path), ("root", "root", 0o755))
        return new

    impl["ensure_dir"] = ensure_dir
    reads = {
        "read_text",
        "tree_digest",
        "readlink",
        "owner_mode",
        "has_group_acl",
        "is_empty_dir",
        "files_inside",
        "xattr_get",
        "list_files",
        "read_bytes",
        "free_bytes",
    }
    return impl, reads


SMART_DEFAULT = {"enable": False, "interval": 1800, "powermode": "never", "tempdiff": 0, "tempmax": 0}


def _omv(w: FakeWorld, calls: list[str]) -> tuple[dict, set[str]]:
    """OMV RPC, confdb and tools on the world (RPC getters are reads, setters are recorded)."""

    def call(service: str, method: str, params: Any = None, **kw: Any) -> Any:
        """The RPCs the blocks use."""
        if not method.startswith(("get", "is")):
            calls.append(f"omv.call {service} {method} {params}")
        lists = {
            ("Smart", "setDeviceSettings"): "conf.service.smartmontools.device",
            ("Smart", "setScheduledTest"): "conf.service.smartmontools.job",
            ("Zfs", "setScrubJob"): "conf.service.zfs.scrubjob",
            ("Zfs", "setSnapshotJob"): "conf.service.zfs.snapshotjob",
            ("DiskMgmt", "setHdParm"): "conf.system.hdparm",
        }
        if (service, method) in lists:
            items = w.confdb.setdefault(lists[(service, method)], [])
            if params["uuid"] == NEW_UUID:
                params = params | {"uuid": f"u-{len(items) + 1}-{method}"}
            items[:] = [x for x in items if x["uuid"] != params["uuid"]] + [params]
            w.dirty = True
            return None
        if (service, method) == ("Smart", "getSettings"):
            return dict(w.confdb.setdefault("conf.service.smartmontools", dict(SMART_DEFAULT)))
        if (service, method) == ("Smart", "setSettings"):
            w.confdb["conf.service.smartmontools"] = dict(params)
            w.dirty = True
            return None
        if (service, method) == ("BorgBackup", "setRepo"):
            w.confdb.setdefault("conf.service.borgbackup.repo", []).append(params | {"uuid": "borg-1"})
            w.dirty = True
            return None
        if (service, method) == ("Backup", "get"):
            return dict(
                w.confdb.setdefault(
                    "conf.system.backup",
                    {
                        "method": "dd",
                        "keep": 7,
                        "keepmode": "days",
                        "root": "",
                        "extraoptions": "",
                        "passwd": "",
                        "sharedfolderref": "",
                    },
                )
            )
        if (service, method) == ("Backup", "set"):
            w.confdb["conf.system.backup"] = dict(params)
            w.dirty = True
            return None
        if (service, method) == ("EmailNotification", "get"):
            return dict(w.confdb.setdefault("conf.system.notification.email", {"enable": False}))
        if (service, method) == ("EmailNotification", "set"):
            w.confdb["conf.system.notification.email"] = dict(params)
            w.dirty = True
            return None
        if (service, method) == ("EmailNotification", "sendTestEmail"):
            return None
        if (service, method) == ("OmvExtras", "set"):
            w.confdb["conf.system.omvextras"] = w.confdb.get("conf.system.omvextras", {}) | params
            w.dirty = True
            return None
        if (service, method) == ("Config", "isDirty"):
            return w.dirty
        if (service, method) == ("UserMgmt", "setGroup"):
            w.groups[params["name"]] = params["gid"]
            w.dirty = True
            return None
        if (service, method) == ("UserMgmt", "setUser"):
            u = w.users.setdefault(params["name"], {"locked": False})
            u.update(
                uid=params["uid"],
                gid=100,
                shell=params["shell"],
                groups=set(params["groups"]),
                keys=list(params["sshpubkeys"]),
                comment=params["comment"],
            )
            w.samba.setdefault(params["name"], False)
            w.dirty = True
            return None
        if (service, method) == ("UserMgmt", "getUser"):
            u = w.users[params["name"]]
            return {
                "name": params["name"],
                "uid": u["uid"],
                "groups": sorted(u["groups"]),
                "shell": u["shell"],
                "email": "",
                "comment": u.get("comment", ""),
                "disallowusermod": False,
                "sshpubkeys": list(u.get("keys", [])),
            }
        if (service, method) == ("Zfs", "doDiscover"):
            mnt = w.confdb.setdefault("conf.system.filesystem.mountpoint", [])
            for ds in w.datasets:
                if not any(m["fsname"] == ds for m in mnt):
                    mnt.append({"uuid": f"mnt-{ds}", "fsname": ds, "dir": w.datasets[ds]["mountpoint"]})
            return None
        if (service, method) == ("ShareMgmt", "set"):
            shares = w.confdb.setdefault("conf.system.sharedfolder", [])
            uuid = params["uuid"] if params["uuid"] != NEW_UUID else f"sf-{params['name']}"
            shares[:] = [s for s in shares if s["uuid"] != uuid]
            shares.append(params | {"uuid": uuid, "privileges": {"privilege": []}})
            w.dirty = True
            return None
        if (service, method) == ("ShareMgmt", "setPrivileges"):
            s = next(s for s in w.confdb["conf.system.sharedfolder"] if s["uuid"] == params["uuid"])
            s["privileges"] = {"privilege": params["privileges"]}
            w.dirty = True
            return None
        if (service, method) == ("SMB", "getSettings"):
            return dict(w.smb)
        if (service, method) == ("SMB", "setSettings"):
            w.smb = dict(params)
            w.dirty = True
            return None
        if (service, method) == ("SMB", "setShare"):
            w.confdb.setdefault("conf.service.smb.share", []).append(
                params | {"uuid": f"smb-{len(w.confdb)}"}
            )
            w.dirty = True
            return None
        if (service, method) == ("FileSystemMgmt", "setMountPoint"):
            uuid = params["id"].rsplit("/", 1)[1]
            w.confdb.setdefault("conf.system.filesystem.mountpoint", []).append(
                {"uuid": f"mnt-{uuid}", "fsname": params["id"], "dir": f"/srv/dev-disk-by-uuid-{uuid}"}
            )
            w.pending.append(("mount", f"/srv/dev-disk-by-uuid-{uuid}"))
            w.dirty = True
            return None
        if (service, method) == ("Mergerfs", "set"):
            pools = w.confdb.setdefault("conf.service.mergerfs.pool", [])
            pools[:] = [x for x in pools if x["name"] != params["name"]]
            pools.append(params | {"uuid": "mfs-1", "mntentref": params.get("mntentref", "mnt-mfs")})
            w.pending.append(("mergerfs", params["name"]))
            w.dirty = True
            return None
        if (service, method) == ("SnapRaid", "setArray"):
            w.confdb.setdefault("conf.service.snapraid.array", []).append(
                {"uuid": "sra-1", "name": params["name"]}
            )
            w.pending.append(("snapraid", params["name"]))
            w.dirty = True
            return None
        if (service, method) == ("SnapRaid", "setDrive"):
            w.confdb.setdefault("conf.service.snapraid.drive", []).append(
                params | {"uuid": f"d-{params['name']}"}
            )
            w.dirty = True
            return None
        if (service, method) == ("SnapRaid", "setRule"):
            w.confdb.setdefault("conf.service.snapraid.rule", []).append(params | {"uuid": "rule-1"})
            w.dirty = True
            return None
        if (service, method) == ("SSH", "get"):
            return dict(w.ssh)
        if (service, method) == ("SSH", "set"):
            w.ssh = dict(params)
            w.dirty = True
            return None
        raise AssertionError(f"unexpected RPC {service}.{method}")

    def tool(*argv: str, **kw: Any) -> str:
        """omv-installproxmox and omv-removekernels."""
        if argv[0] == "omv-installproxmox":
            w.pkgs.add(f"proxmox-kernel-{argv[1]}")
        elif argv[0] == "omv-removekernels":
            w.pkgs -= {p for p in w.pkgs if re.match(r"linux-(image|headers)-", p)}
        return ""

    def stage_prepare() -> None:
        """Render OMV's defaults into the pillar."""
        if 'OMV_SSHD_X11FORWARDING="no"' in w.files.get("/etc/default/openmediavault", ""):
            w.files["/srv/pillar/omv/default.sls"] = "SSHD_X11FORWARDING: no\n"

    def apply_changes() -> None:
        """Nothing pending any more; sshd now runs with the stored SSH settings."""
        w.dirty = False
        w.ssh_applied = dict(w.ssh)
        for kind, what in w.pending:
            if kind == "mount":
                w.mounts.add(what)
                w.dirs.setdefault(what, "empty")
            elif kind == "mergerfs":
                mp = f"/srv/mergerfs/{what}"
                pool = next(x for x in w.confdb["conf.service.mergerfs.pool"] if x["name"] == what)
                w.mounts.add(mp)
                w.xattrs[f"{mp}/.mergerfs"] = {
                    "user.mergerfs.srcmounts": pool["paths"],
                    "user.mergerfs.category.create": pool["createpolicy"],
                    "user.mergerfs.minfreespace": str(pool["minfreespace"] * 1024**3),
                }
            elif kind == "snapraid":
                w.paths.add(f"/etc/snapraid/{what}.conf")
        w.pending.clear()

    impl = {
        "call": call,
        "is_dirty": lambda: w.dirty,
        "apply_changes": apply_changes,
        "confdb_read": lambda id, uuid=None, secret=False: w.confdb.get(id),
        "confdb_update": lambda id, obj: w.confdb.__setitem__(id, obj),
        "deploy": lambda *m: None,
        "stage_prepare": stage_prepare,
        "installed": lambda: True,
        "run_installer": lambda script: w.pkgs.add("openmediavault-omvextrasorg"),
        "tool": tool,
    }
    return impl, {"is_dirty", "confdb_read", "installed", "call"}


def _host(w: FakeWorld, boot: list[str]) -> tuple[dict, set[str]]:
    """Host facts and actions on the world."""

    def write_sys(path: str, value: str) -> None:
        """Write a kernel value."""
        w.sysfs[path] = value

    def modprobe(module: str) -> None:
        """Load a module."""
        w.paths.add(f"/sys/module/{module}")

    def debconf_set(line: str) -> None:
        """Preseed."""
        pkg, question, _type, value = line.split(" ", 3)
        w.debconf[pkg] = w.debconf.get(pkg, "") + f"* {question.split('/')[-1]}: {value}\n"

    def run_tool(argv: list[str], **kw: Any) -> str:
        """dpkg-reconfigure grub writes the removable path."""
        if argv[:1] == ["dpkg-reconfigure"]:
            w.paths.add("/boot/efi/EFI/BOOT/BOOTX64.EFI")
        return ""

    impl = {
        "boot_id": lambda: boot[0],
        "reboot": lambda: None,
        "is_root": lambda: True,
        "mail_queue_empty": lambda: True,
        "sleep": lambda s: None,
        "journal_event": lambda *a, **kw: None,
        "os_release": lambda: dict(w.os),
        "dpkg_arch": lambda: w.arch,
        "kernel": lambda: w.kernel,
        "cpuinfo": lambda: w.cpu,
        "mem_total": lambda: w.mem,
        "exists": lambda p: p in w.paths,
        "efi_boot": lambda: w.efi,
        "url_ok": lambda u: not any(o in u for o in w.offline),
        "fetch": lambda u, **kw: b"#!/bin/bash\n",
        "gpu_vendors": lambda: set(w.gpus),
        "read_sys": lambda p: w.sysfs.get(p),
        "write_sys": write_sys,
        "run_tool": run_tool,
        "update_initramfs": lambda: None,
        "modprobe": modprobe,
        "debconf_get": lambda pkg: w.debconf.get(pkg, ""),
        "debconf_set": debconf_set,
    }
    reads = {
        "boot_id",
        "is_root",
        "mail_queue_empty",
        "os_release",
        "dpkg_arch",
        "kernel",
        "cpuinfo",
        "mem_total",
        "exists",
        "efi_boot",
        "url_ok",
        "gpu_vendors",
        "read_sys",
        "debconf_get",
    }
    return impl, reads


def _disks(w: FakeWorld) -> tuple[dict, set[str]]:
    """Disks on the world."""

    def swapoff(dev: str) -> None:
        """Stop swapping."""
        for s in w.swaps:
            if s["path"] == dev:
                s["active"] = False

    def set_attrs(disk: str, partn: int, attrs: str) -> None:
        """Set GPT attributes."""
        w.attrs[f"{disk}{partn}"] = attrs

    def blkid(dev: str, tag: str) -> str:
        """TYPE/LABEL/UUID of a by-id part1."""
        name = dev.removeprefix("/dev/disk/by-id/").removesuffix("-part1")
        x = w.xfs.get(name)
        if x is None:
            return ""
        return {"TYPE": "xfs", "LABEL": x["label"], "UUID": x["uuid"]}[tag]

    def prepare_xfs(name: str, label: str, uuid: str | None = None) -> None:
        """Partition + mkfs."""
        w.xfs[name] = {"label": label, "uuid": uuid or f"uuid-{label}"}
        w.paths.add(f"/dev/disk/by-id/{name}-part1")
        w.disk_state[name] = "data"

    impl = {
        "snapraid_fix": lambda conf, name, logfile: w.fix_ok,
        "by_id": lambda n: w.byid.get(n),
        "system_disk": lambda: w.system_disk,
        "place_of": lambda path: w.places.get(path),
        "rotational": lambda dev: dev.startswith("/dev/sd"),
        "has_apm": lambda dev: dev in w.apm,
        "resolve": lambda path: w.byid.get(path.removeprefix("/dev/disk/by-id/"), path),
        "parent_disk": lambda dev: re.sub(r"(?<=\d)p\d+$|(?<=[a-z])\d+$", "", dev),
        "transport": lambda d: w.transports.get(d, ""),
        "model": lambda d: "FAKE",
        "pttype": lambda d: "gpt",
        "swap_partitions": lambda d: [{k: s[k] for k in ("path", "uuid", "partn")} for s in w.swaps],
        "active_swaps": lambda: [s["path"] for s in w.swaps if s.get("active")],
        "swapoff": swapoff,
        "part_attrs": lambda d, n: w.attrs.get(f"{d}{n}", ""),
        "set_part_attrs": set_attrs,
        "state": lambda n, status: (
            "busy" if n in status else w.disk_state.get(n, "free" if n in w.byid else "missing")
        ),
        "wipe": lambda n: w.disk_state.__setitem__(n, "free"),
        "is_mountpoint": lambda p: p in w.mounts,
        "chattr_immutable": lambda p, on=True: (w.immutable.add if on else w.immutable.discard)(p),
        "immutable": lambda p: p in w.immutable,
        "blkid": blkid,
        "size": lambda dev: w.sizes.get(dev, 16 * 1024**3),
        "labels": lambda: [x["label"] for x in w.xfs.values()],
        "prepare_xfs": prepare_xfs,
    }
    reads = {
        "blkid",
        "size",
        "labels",
        "state",
        "is_mountpoint",
        "immutable",
        "by_id",
        "system_disk",
        "place_of",
        "rotational",
        "has_apm",
        "resolve",
        "parent_disk",
        "transport",
        "model",
        "pttype",
        "swap_partitions",
        "active_swaps",
        "part_attrs",
    }
    return impl, reads


def _systemd(w: FakeWorld) -> tuple[dict, set[str]]:
    """systemd on the world's unit set (zram swap starts when its unit starts)."""

    def start(unit: str) -> None:
        """Start a unit."""
        w.units.add(unit)
        if unit.startswith("mnt-") and unit.endswith(".mount"):
            w.mounts.add("/" + unit.removesuffix(".mount").replace("-", "/"))
        if unit == "dev-zram0.swap":
            w.sysfs["/proc/swaps"] = w.sysfs.get("/proc/swaps", "") + "\n/dev/zram0 partition 4G 0 100"

    impl = {
        "daemon_reload": lambda: None,
        "is_active": lambda u: u in w.units,
        "is_enabled": lambda u: u in w.units,
        "start": start,
        "stop": lambda u, check=True: w.units.discard(u),
        "restart": lambda u: w.units.add(u),
        "reset_failed": lambda u: None,
        "enable_now": start,
        "disable_now": lambda u: w.units.discard(u),
        "mount_unit": lambda path: path.strip("/").replace("/", "-") + ".mount",
    }
    return impl, {"is_active", "is_enabled", "mount_unit"}


def _users(w: FakeWorld) -> tuple[dict, set[str]]:
    """Accounts on the world."""
    from omve.system.users import User

    def user(name: str) -> User | None:
        """A user with its groups (primary included)."""
        u = w.users.get(name)
        if u is None:
            return None
        prim = next((g for g, gid in w.groups.items() if gid == u["gid"]), str(u["gid"]))
        return User(
            name, u["uid"], u["gid"], f"/home/{name}", u["shell"], frozenset(set(u["groups"]) | {prim})
        )

    def add_user(name: str, uid: int, gid: int) -> None:
        """useradd."""
        w.users[name] = {
            "uid": uid,
            "gid": gid,
            "shell": "/usr/sbin/nologin",
            "groups": set(),
            "locked": True,
        }

    def lock(name: str, shell: str | None = None) -> None:
        """usermod -L."""
        w.users[name]["locked"] = True
        if shell:
            w.users[name]["shell"] = shell

    def sshd(user: str) -> dict[str, str]:
        """Effective sshd values from the applied settings and OMVE's defaults block."""
        s = w.ssh_applied
        block = "OMV_SSHD_ALLOWGROUPS" in w.files.get("/etc/default/openmediavault", "")
        out = {
            "permitrootlogin": "no" if not s.get("permitrootlogin") else "yes",
            "allowtcpforwarding": "no" if not s.get("tcpforwarding") else "yes",
            "passwordauthentication": "yes" if s.get("passwordauthentication") else "no",
            "maxauthtries": "3" if "MaxAuthTries 3" in s.get("extraoptions", "") else "6",
            "x11forwarding": "no" if block else "yes",
        }
        if block:
            out["allowgroups"] = "_ssh"
        return out

    def set_policy(p: str, v: int) -> None:
        """pdbedit -P -C."""
        w.samba_policy[p] = v

    def make_home(name: str, home: str) -> None:
        """A 0700 home."""
        w.homes[home] = 0o700

    impl = {
        "user": user,
        "user_by_uid": lambda uid: next((n for n, u in w.users.items() if u["uid"] == uid), None),
        "group_gid": lambda n: w.groups.get(n),
        "group_by_gid": lambda gid: next((n for n, g in w.groups.items() if g == gid), None),
        "locked": lambda n: w.users[n]["locked"],
        "add_group": lambda n, gid: w.groups.__setitem__(n, gid),
        "add_service_user": add_user,
        "lock": lock,
        "add_to_group": lambda n, g: w.users[n]["groups"].add(g),
        "make_home": make_home,
        "home_mode": lambda h: w.homes.get(h),
        "samba_disabled": lambda n: w.samba.get(n, True),
        "samba_disable": lambda n: w.samba.__setitem__(n, True),
        "samba_policy": lambda p: None if w.samba_policy is None else w.samba_policy.get(p),
        "set_samba_policy": set_policy,
        "nopasswd_rules": lambda: list(w.nopasswd),
        "sshd_effective": sshd,
        "sshd_test": lambda: None,
        "first_ip": lambda: "192.0.2.10",
    }
    reads = {
        "user",
        "user_by_uid",
        "group_gid",
        "group_by_gid",
        "locked",
        "home_mode",
        "samba_disabled",
        "samba_policy",
        "nopasswd_rules",
        "sshd_effective",
        "first_ip",
    }
    return impl, reads


def _zfs(w: FakeWorld) -> tuple[dict, set[str]]:
    """ZFS on the world: pools, datasets (mounted when their pool is), properties."""
    defaults = {"compression": "lz4", "atime": "off", "xattr": "sa", "acltype": "posix", "mounted": "yes"}

    def mount(pool: str, mp: str) -> None:
        """Pool and its datasets mounted; the folder exists."""
        w.mounts.add(mp)
        w.dirs.setdefault(mp, "empty")
        w.datasets.setdefault(pool, {"mountpoint": mp})

    def create_pool(pool: str, mp: str, vdevs: list) -> None:
        """New pool."""
        w.pools[pool] = {
            "mountpoint": mp,
            "vdevs": list(vdevs),
            "autotrim": "off",
            "feature@block_cloning": "enabled",
        }
        mount(pool, mp)

    def import_pool(pool: str, pool_id: str) -> None:
        """Import a pool offered by the scan."""
        w.pools[pool] = w.importable.pop(pool)
        mount(pool, w.pools[pool]["mountpoint"])

    def status(pool: str | None = None) -> str:
        """Device names of the pools."""
        names = [pool] if pool else list(w.pools)
        return " ".join(
            f"/dev/disk/by-id/{d}" for p in names if p in w.pools for _, ds in w.pools[p]["vdevs"] for d in ds
        )

    def create(ds: str, props: dict) -> None:
        """New dataset under its parent's mountpoint."""
        parent = ds.rsplit("/", 1)[0]
        mp = w.datasets[parent]["mountpoint"] + "/" + ds.rsplit("/", 1)[1]
        w.datasets[ds] = {"mountpoint": mp, **props}
        w.dirs[mp] = "empty"
        w.owners[mp] = ("root", "root", 0o755)

    def get(ds: str, prop: str) -> str:
        """A property (defaults for the root dataset's tuning)."""
        if ds not in w.datasets:
            return ""
        d = w.datasets[ds]
        return str(d.get(prop, defaults.get(prop, "")))

    impl = {
        "pool_exists": lambda p: p in w.pools,
        "importable": lambda p, names: "123" if p in w.importable else "",
        "import_pool": import_pool,
        "create_pool": create_pool,
        "add_vdevs": lambda p, v: w.pools[p]["vdevs"].extend(v),
        "status_devices": lambda p: status(p),
        "all_status": lambda: status(),
        "health": lambda p: "ONLINE" if p in w.pools else "",
        "pool_get": lambda p, k: str(w.pools[p].get(k, "")),
        "pool_set": lambda p, k, v: w.pools[p].__setitem__(k, v),
        "exists": lambda ds: ds in w.datasets,
        "get_bytes": lambda ds, prop: 0,
        "get": get,
        "create": create,
        "set_prop": lambda ds, k, v: w.datasets[ds].__setitem__(k, "posix" if v == "posixacl" else v),
        "mounted": lambda ds: ds in w.datasets,
        "datasets": lambda p: [d for d in w.datasets if d == p or d.startswith(p + "/")],
    }
    reads = {
        "pool_exists",
        "importable",
        "status_devices",
        "all_status",
        "health",
        "pool_get",
        "exists",
        "get",
        "mounted",
        "datasets",
    }
    return impl, reads


def _docker(w: FakeWorld) -> tuple[dict, set[str]]:
    """Docker engine: installed with docker-ce, root dir and driver from daemon.json once started."""

    def info(fmt: str) -> str:
        """docker info fields."""
        if "docker.service" not in w.units:
            return ""
        cfg = json.loads(w.files.get("/etc/docker/daemon.json", "{}"))
        return {
            "{{.DockerRootDir}}": cfg.get("data-root", "/var/lib/docker"),
            "{{.Driver}}": cfg.get("storage-driver", "overlayfs"),
            "{{json .SecurityOptions}}": w.docker_security,
            "{{.ContainersRunning}}": str(w.docker_running),
        }[fmt]

    def compose(project: str, app_dir: str, *args: str, timeout: float = 900) -> str:
        """compose up marks every service running/healthy."""
        if args[:1] == ("up",):
            pr = w.projects.setdefault(project, {})
            svcs = pr.get("config", {}).get("services", {})
            pr["containers"] = [
                {
                    "name": f"{project}-{s}-1",
                    "service": s,
                    "state": "running",
                    "health": "healthy" if "healthcheck" in c else "",
                    "image": c.get("image", ""),
                }
                for s, c in svcs.items()
            ]
        if args[:1] == ("down",):
            w.projects.get(project, {}).pop("containers", None)
        return ""

    impl = {
        "installed": lambda: "docker-ce" in w.pkgs,
        "info": info,
        "validate_config": lambda path: None,
        "key_fingerprints": lambda path: list(w.docker_key_fprs) if path in w.files else [],
        "key_fingerprints_of": lambda data: list(w.docker_key_fprs),
        "group_members": lambda: list(w.docker_group),
        "compose": compose,
        "compose_config": lambda project, app_dir: w.projects[project]["config"],
        "project_containers": lambda project: list(w.projects.get(project, {}).get("containers", [])),
        "projects": lambda: sorted(p for p, v in w.projects.items() if v.get("containers")),
        "compose_attached": lambda project, app_dir, *args: 0,
        "update_project": lambda project: 0,
    }
    reads = {
        "installed",
        "info",
        "validate_config",
        "key_fingerprints",
        "key_fingerprints_of",
        "group_members",
        "compose_config",
        "project_containers",
        "projects",
    }
    return impl, reads


def _borg(w: FakeWorld) -> tuple[dict, set[str]]:
    """Borg repositories (opens when the pass file holds the repo's passphrase)."""
    from omve.system.proc import Result

    def init(repo: str) -> None:
        """New repo with the current passphrase."""
        w.borg_repos[repo] = w.files.get("/etc/omve/backup.pass", "")

    impl = {
        "is_repo": lambda r: r in w.borg_repos,
        "opens": lambda r: w.borg_repos.get(r) == w.files.get("/etc/omve/backup.pass"),
        "init": init,
        "run": lambda *a, **kw: Result(("borg", *a), 0, "", ""),
        "archives": lambda r, cache=None: 0,
        "repo_size": lambda r, cache=None: 0,
    }
    return impl, {"get_bytes", "is_repo", "opens", "archives", "repo_size"}


def _virt(w: FakeWorld) -> tuple[dict, set[str]]:
    """libvirt pools."""

    impl = {
        "pool_info": lambda n: dict(w.vpools[n]) if n in w.vpools else None,
        "pool_define_dir": lambda n, t: w.vpools.__setitem__(
            n, {"State": "inactive", "Autostart": "no", "Target": t}
        ),
        "pool_start": lambda n: w.vpools[n].__setitem__("State", "running"),
        "pool_autostart": lambda n: w.vpools[n].__setitem__("Autostart", "yes"),
        "running": lambda: [],
    }
    return impl, {"pool_info", "running"}


@dataclass
class FakeIdle:
    """system/idle: counts the waits."""

    calls: list[str]

    def wait_idle(self) -> None:
        """Record a wait for idle."""
        self.calls.append("idle.wait_idle")


@dataclass
class FakeSys:
    """The system facade with fakes over one FakeWorld; `calls` lists every action in order."""

    calls: list[str] = field(default_factory=list)
    world: FakeWorld = field(default_factory=FakeWorld)

    def __post_init__(self) -> None:
        """Create the fake adapters sharing one call list and one world."""
        self.boot = ["boot-1"]
        self.idle = FakeIdle(self.calls)
        for name, (impl, reads) in {
            "apt": _apt(self.world),
            "files": _files(self.world),
            "omv": _omv(self.world, self.calls),
            "host": _host(self.world, self.boot),
            "disks": _disks(self.world),
            "systemd": _systemd(self.world),
            "users": _users(self.world),
            "zfs": _zfs(self.world),
            "docker": _docker(self.world),
            "virt": _virt(self.world),
            "borg": _borg(self.world),
        }.items():
            setattr(self, name, Adapter(name, self.calls, impl, reads))

    def actions(self, prefix: str = "") -> list[str]:
        """Recorded actions (optionally only those starting with prefix), idle waits left out."""
        return [c for c in self.calls if c != "idle.wait_idle" and c.startswith(prefix)]


class FakeClock:
    """sleep() that only records how long it would have slept."""

    def __init__(self) -> None:
        """No sleeps yet."""
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Record a sleep."""
        self.slept.append(seconds)
