#!/usr/bin/env python3
"""Check the OMVE profile (profiles/profile.yaml copied and edited by the owner) before anything changes.

There is no defaults file: the profile must carry every key of the template (check_structure),
and no other key. Reads the profile as JSON on stdin. Prints one line per problem (in Spanish, for the
user) and exits 1 if there is any; prints nothing and exits 0 when it is valid.

Every value of the profile ends up in a root command (zfs, chown, omv-rpc...): names and paths
are checked against strict patterns here so a typo, or a path such as "../../etc", can never
reach those commands.
"""
import json
import re
import sys

NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")                # Linux user/group
POOL = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")         # ZFS pool
DS_PART = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")              # one component of a dataset path
DISK = re.compile(r"^[A-Za-z0-9_.:+-]{1,200}$")               # name under /dev/disk/by-id
MOUNT = re.compile(r"^/[A-Za-z0-9_.:+/-]*$")                  # mountpoint
SHARE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")                 # OMV shared folder / Samba share
PKG = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,100}$")             # Debian package
PROP = re.compile(r"^[a-z][a-z0-9_:.]{0,63}$")                # ZFS property name
PROP_VALUE = re.compile(r"^[A-Za-z0-9_.:,+/=@-]{1,200}$")     # ZFS property value
MODE = re.compile(r"^[0-7]{3,4}$")
EMAIL = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252}[A-Za-z0-9])?$")
# Data vdevs and the fewest disks each needs. Support vdevs (cache, log, special, spare, dedup)
# are left out on purpose: add them by hand later with `zpool add` if ever needed.
VDEV_TYPES = {"stripe": 1, "mirror": 2, "raidz": 2, "raidz1": 2, "raidz2": 3, "raidz3": 4}
EXTRA_VDEVS = {"cache", "log", "special", "spare", "dedup"}
USES = {"compose", "docker-data", "vms", "backup", "events"}
SNAP_UNITS = {"hourly", "daily", "weekly", "monthly"}

errors = []


def err(msg):
    """Record one problem."""
    errors.append(msg)


def is_int(v, lo=None, hi=None):
    """True for an int (not a bool) inside [lo, hi]."""
    return (isinstance(v, int) and not isinstance(v, bool)
            and (lo is None or v >= lo) and (hi is None or v <= hi))


def check_re(rx, v, what):
    """The value must be a string matching the pattern."""
    if not isinstance(v, str) or not rx.match(v):
        err(f"{what}: invalid value {v!r}")
        return False
    return True


def check_path_safe(v, what):
    """No '.' or '..' components in a path."""
    if isinstance(v, str) and any(p in (".", "..") for p in v.split("/")):
        err(f"{what}: the path cannot contain '.' or '..' ({v!r})")


def check_bool(v, what):
    """The value, when given, must be true or false."""
    if v is not None and not isinstance(v, bool):
        err(f"{what}: must be true or false ({v!r})")


# Every key of the profile. A dict lists required keys; a "?" before a key makes it optional;
# a one-item list is a list whose items follow that schema; ANY_MAP is a map with free keys
# (checked later); None is a value of any type (checked later).
ANY_MAP = "any-map"
SCHEMA = {
    "kernel": {"pve_version": None},
    "plugins": None, "tools": None, "hw_packages": None,
    "memory": {"arc_max_gib": None, "zram_percent": None},
    "system": {"care": None, "journal_max": None, "writecache_flush_daily": None},
    "admin": {"user": None, "uid": None, "password": None, "ssh_keys": None},
    "smb": {"user": None, "uid": None, "password": None},
    "ssh": {"port": None},
    "language": None,
    "id_ranges": [{"name": None, "first": None, "last": None}],
    "media_group": {"name": None, "gid": None},
    "services": [{"name": None, "uid": None, "groups": None}],
    "pools": [{"name": None, "role": None, "mountpoint": None, "create": None,
               "?spindown_minutes": None, "?import": None, "?wipe": None}],
    "datasets": [{"path": None, "?properties": ANY_MAP, "?use": None, "?folders": None,
                  "?owner": {"?user": None, "?group": None, "?mode": None, "?acl": None},
                  "?share": {"name": None, "?samba": None}, "?snapshots": ANY_MAP,
                  "?backup": None}],
    "docker": {"enabled": None},
    "virtualization": {"enabled": None, "shutdown_timeout": None},
    "dashboard": {"enabled": None},
    "events": {"keep_months": None},
    "health": {"system_backup": {"method": None, "keep": None}},
    "disks": {"spindown_minutes": None},
    "array": {"enabled": None, "name": None, "mountpoint": None, "data": None, "parity": None,
               "create_policy": None, "min_free": None, "wipe": None, "delete_threshold": None,
               "scrub": {"percent": None, "older_days": None, "weekday": None},
               "folders": [{"path": None, "?use": None, "?folders": None,
                            "?owner": {"?user": None, "?group": None, "?mode": None, "?acl": None},
                            "?share": {"name": None, "?samba": None}}]},
    "backup": {"enabled": None, "passphrase": None, "keep": {"daily": None, "weekly": None, "monthly": None},
               "check_day": None, "exclude": None},
    "nightly": {"time": None},
    "mail": {"to": None, "password": None, "server": None, "port": None, "tls": None,
             "user": None, "cc": None},
}
# Keys that existed in OMVE or in older profiles: a clear hint instead of "unknown key".
REMOVED = {
    "usb": "now called system (care, journal_max, writecache_flush_daily)",
}


def check_structure(node, schema, where):
    """Missing and unknown keys, recursively. Returns False when the shape is wrong here."""
    if schema is None:
        return True
    if schema == ANY_MAP:
        if not isinstance(node, dict):
            err(f"{where}: must be a map (key: value)")
            return False
        return True
    if isinstance(schema, list):
        if not isinstance(node, list):
            err(f"{where}: must be a list")
            return False
        for i, item in enumerate(node):
            check_structure(item, schema[0], f"{where}[{i + 1}]")
        return True
    if not isinstance(node, dict):
        err(f"{where or 'the profile'}: must be a map (key: value)")
        return False
    keys = {k.lstrip("?"): k.startswith("?") for k in schema}
    for k in node:
        path = f"{where}.{k}" if where else k
        if k in REMOVED:
            err(f"{path}: {REMOVED[k]}")
        elif k not in keys:
            err(f"{path}: unknown key (misspelt?). The valid ones are in profiles/profile.yaml")
    for k, optional in keys.items():
        path = f"{where}.{k}" if where else k
        if k not in node:
            if not optional:
                err(f"{path}: this key is missing. Copy it from profiles/profile.yaml with its value")
            continue
        sub = schema[("?" if optional else "") + k]
        check_structure(node[k], sub, path)
    return True


def check_base(c):
    """System, memory and system disk settings."""
    k = (c.get("kernel") or {}).get("pve_version") or ""
    if k and not re.match(r"^[6-9]\.[0-9]{1,2}$", str(k)):
        err(f"kernel.pve_version: invalid version {k!r} (example: 6.17)")
    for key in ("tools", "plugins"):
        for p in c.get(key) or []:
            check_re(PKG, p, key)
    if c.get("hw_packages", "auto") not in ("auto", "no"):
        err("hw_packages: must be auto or no")
    mem = c.get("memory") or {}
    if mem.get("arc_max_gib") is not None and not is_int(mem.get("arc_max_gib"), 1, 4096):
        err("memory.arc_max_gib: whole number of GiB (or null)")
    if not is_int(mem.get("zram_percent", 50), 1, 200):
        err("memory.zram_percent: integer from 1 to 200")
    if "usb" in c:
        err("usb: now called system (care: true/false, journal_max, writecache_flush_daily)")
    sysd = c.get("system") or {}
    check_bool(sysd.get("care"), "system.care")
    if not re.match(r"^[0-9]{1,5}[KMG]$", str(sysd.get("journal_max", "64M"))):
        err("system.journal_max: size like 64M")
    check_bool(sysd.get("writecache_flush_daily"), "system.writecache_flush_daily")
    port = (c.get("ssh") or {}).get("port", 22)
    if not is_int(port, 1, 65535):
        err("ssh.port: integer from 1 to 65535")
    if not is_int((c.get("virtualization") or {}).get("shutdown_timeout", 60), 10, 600):
        err("virtualization.shutdown_timeout: seconds from 10 to 600")
    langs = ("auto", "es", "en", "pt", "fr", "de", "it")
    if c.get("language", "auto") not in langs:
        err("language: auto, es, en, pt, fr, de or it")


def check_accounts(c):
    """Admin, Samba user, media group, ID ranges and service accounts."""
    for key in ("admin", "smb"):
        a = c.get(key) or {}
        check_re(NAME, a.get("user"), f"{key}.user")
        if not is_int(a.get("uid"), 1000, 59999):
            err(f"{key}.uid: integer from 1000 to 59999")
    for k in (c.get("admin") or {}).get("ssh_keys") or []:
        if not isinstance(k, str) or "\n" in k.strip():
            err("admin.ssh_keys: each key on a single line")
    g = c.get("media_group") or {}
    check_re(NAME, g.get("name"), "media_group.name")
    if not is_int(g.get("gid"), 1000, 59999):
        err("media_group.gid: integer from 1000 to 59999")
    for r in c.get("id_ranges") or []:
        if not (isinstance(r, dict) and is_int(r.get("first"), 1000, 59999)
                and is_int(r.get("last"), 1000, 59999) and r["first"] <= r["last"]):
            err(f"id_ranges: invalid range {r!r}")
    for s in c.get("services") or []:
        if not isinstance(s, dict):
            err(f"services: invalid entry {s!r}")
            continue
        check_re(NAME, s.get("name"), "services.name")
        if not is_int(s.get("uid"), 1000, 59999):
            err(f"services {s.get('name')!r}: uid integer from 1000 to 59999")
        for grp in s.get("groups") or []:
            check_re(NAME, grp, f"services {s.get('name')!r}: group")


def check_pools(c):
    """Pools: names, role, mountpoints, disks, rebuild flags and spin-down."""
    names = []
    if not is_int((c.get("disks") or {}).get("spindown_minutes"), 0, 330):
        err("disks.spindown_minutes: minutes from 0 (never) to 330")
    for p in c.get("pools") or []:
        if not isinstance(p, dict):
            err(f"pools: invalid entry {p!r}")
            continue
        n = p.get("name")
        if not check_re(POOL, n, "pools.name"):
            continue
        if n in names:
            err(f"pools: pool {n} is repeated")
        names.append(n)
        if p.get("mountpoint") is not None and check_re(MOUNT, p["mountpoint"], f"pool {n}: mountpoint"):
            check_path_safe(p["mountpoint"], f"pool {n}: mountpoint")
            if p["mountpoint"] in ("/", "/boot", "/etc", "/usr", "/var", "/root", "/home"):
                err(f"pool {n}: mountpoint {p['mountpoint']} is a system folder")
        check_bool(p.get("import"), f"pool {n}: import")
        check_bool(p.get("wipe"), f"pool {n}: wipe")
        if p.get("spindown_minutes") is not None and not is_int(p["spindown_minutes"], 0, 330):
            err(f"pool {n}: spindown_minutes from 0 (never) to 330")
        if p.get("role") not in ("bulk", "fast"):
            err(f"pool {n}: role must be bulk (hard disks) or fast (SSD/NVMe)")
        seen = set()
        for vdev in p.get("create") or []:
            if not (isinstance(vdev, dict) and len(vdev) == 1):
                err(f"pool {n}: each item of create is {{type: [disks]}}")
                continue
            t, disks = next(iter(vdev.items()))
            if t in EXTRA_VDEVS:
                err(f"pool {n}: OMVE does not create {t} vdevs; add it by hand afterwards (zpool add)")
                continue
            if t not in VDEV_TYPES:
                err(f"pool {n}: invalid vdev type {t!r} (stripe, mirror, raidz1, raidz2, raidz3)")
                continue
            if not isinstance(disks, list) or len(disks) < VDEV_TYPES[t]:
                err(f"pool {n}: a {t} vdev needs at least {VDEV_TYPES[t]} disk(s)")
                continue
            for d in disks:
                if check_re(DISK, d, f"pool {n}: disk") and d in seen:
                    err(f"pool {n}: disk {d} is repeated")
                seen.add(d)
    return names


def check_datasets(c):
    """Datasets: path, properties, use, folders, owner, share and snapshots."""
    users = {(c.get(k) or {}).get("user") for k in ("admin", "smb")}
    users |= {s.get("name") for s in c.get("services") or [] if isinstance(s, dict)}
    uses, paths = {}, set()
    for d in c.get("datasets") or []:
        if not isinstance(d, dict):
            err(f"datasets: invalid entry {d!r}")
            continue
        path = d.get("path")
        parts = path.split("/") if isinstance(path, str) else []
        if (len(parts) < 2 or not POOL.match(parts[0])
                or not all(DS_PART.match(x) and x not in (".", "..") for x in parts[1:])):
            err(f"datasets.path: invalid path {path!r} (example: tank/media)")
            continue
        if path in paths:
            err(f"datasets: {path} is repeated")
        paths.add(path)
        for k, v in (d.get("properties") or {}).items():
            check_re(PROP, k, f"{path}: property")
            check_re(PROP_VALUE, str(v), f"{path}: value of {k}")
        u = d.get("use")
        if u is not None:
            if u not in USES:
                err(f"{path}: use must be one of {', '.join(sorted(USES))}")
            elif u in uses:
                err(f"{path}: use: {u} is already taken by {uses[u]} (only one per use)")
            uses[u] = path
        for f in d.get("folders") or []:
            if (not isinstance(f, str) or not f or "/" in f or f in (".", "..")
                    or f.startswith("-") or any(ch in f for ch in "\n\t\0")):
                err(f"{path}: invalid folder {f!r} (a name, no '/')")
        o = d.get("owner") or {}
        for k in ("user", "group"):
            if o.get(k) is not None:
                check_re(NAME, o[k], f"{path}: owner.{k}")
        if o.get("mode") is not None and not MODE.match(str(o["mode"])):
            err(f"{path}: owner.mode like \"0750\" (in quotes)")
        check_bool(o.get("acl"), f"{path}: owner.acl")
        sh = d.get("share") or {}
        if sh:
            check_re(SHARE, sh.get("name"), f"{path}: share.name")
            for su in sh.get("samba") or []:
                if check_re(NAME, su, f"{path}: share.samba") and su not in users:
                    err(f"{path}: share.samba uses {su!r}, which is not an account of the profile")
        sn = d.get("snapshots") or {}
        for k, v in sn.items():
            if k == "recursive":
                check_bool(v, f"{path}: snapshots.recursive")
            elif k not in SNAP_UNITS:
                err(f"{path}: snapshots.{k} no existe (hourly, daily, weekly, monthly)")
            elif not is_int(v, 1, 1000):
                err(f"{path}: snapshots.{k} is how many are kept (integer)")
    # A stack folder (direct child of the `use: compose` dataset) belongs to OMV's Compose plugin,
    # which sets it to its own owner and mode on every apply: `owner` only applies to its folders.
    comp = uses.get("compose")
    for d in c.get("datasets") or []:
        p = d.get("path") if isinstance(d, dict) else None
        if comp and isinstance(p, str) and p.rsplit("/", 1)[0] == comp and d.get("owner") and not d.get("folders"):
            err(f"{p}: is a stack folder and OMV's Compose plugin manages it; owner only "
                "applies to its folders (e.g. folders: [data]): remove owner or add folders")
    for u, why in (("backup", "for backups must have owner.mode \"0700\" (it holds the whole system)"),
                   ("events", "for events must have owner.mode \"0700\" (it holds users and IPs)")):
        if uses.get(u):
            mode = str(next(d for d in c["datasets"] if d.get("path") == uses[u]).get("owner", {}).get("mode", ""))
            if mode not in ("700", "0700"):
                err(f"{uses[u]}: the dataset {why}")
    sb = (c.get("health") or {}).get("system_backup") or {}
    if sb.get("method", "dd") not in ("dd", "ddfull", "fsarchiver", "borg", "rsync"):
        err("health.system_backup.method: dd, ddfull, fsarchiver, borg o rsync")
    if not is_int(sb.get("keep", 4), 1, 100):
        err("health.system_backup.keep: how many images are kept (integer)")


TIER = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,7}$")              # array tier (XFS labels: 12 chars)
FOLDER = re.compile(r"^[A-Za-z0-9_.-]{1,64}(/[A-Za-z0-9_.-]{1,64}){0,4}$")
POLICIES = {"epmfs", "eplfs", "eplus", "epff", "mfs", "lfs", "lus", "ff", "mspmfs", "msplfs",
            "msplus", "pfrd", "eppfrd", "msppfrd", "rand", "eprand"}


def check_array(c):
    """array: hard disks as XFS + MergerFS + SnapRAID (spec 0.14)."""
    d = c.get("array") or {}
    check_bool(d.get("enabled"), "array.enabled")
    check_bool(d.get("wipe"), "array.wipe")
    if d.get("enabled") is not True:
        return
    check_array_jobs(d)
    name = d.get("name")
    if not isinstance(name, str) or not TIER.match(name):
        err(f"array.name: letters and digits, starting with a letter, 8 at most ({name!r})")
    elif name in {p.get("name") for p in c.get("pools") or [] if isinstance(p, dict)}:
        err(f"array.name: {name} is already the name of a ZFS pool")
    mp = d.get("mountpoint")
    if check_re(MOUNT, mp, "array.mountpoint"):
        check_path_safe(mp, "array.mountpoint")
        if mp in ("/", "/boot", "/etc", "/usr", "/var", "/root", "/home", "/srv"):
            err(f"array.mountpoint: {mp} is a system folder")
        if mp in {p.get("mountpoint") for p in c.get("pools") or [] if isinstance(p, dict)}:
            err(f"array.mountpoint: {mp} is already a ZFS pool's")
    data, parity = d.get("data"), d.get("parity")
    if not isinstance(data, list) or not data:
        err("array.data: list with at least one data disk (names from /dev/disk/by-id)")
        data = []
    if not isinstance(parity, list) or not 1 <= len(parity) <= 2:
        err("array.parity: list with 1 or 2 parity disks")
        parity = parity if isinstance(parity, list) else []
    in_pools = set()
    for p in c.get("pools") or []:
        for vdev in (p.get("create") or []) if isinstance(p, dict) else []:
            if isinstance(vdev, dict):
                for disks in vdev.values():
                    in_pools |= set(disks or [])
    seen = set()
    for disk in data + parity:
        if check_re(DISK, disk, "array: disk"):
            if disk in seen:
                err(f"array: disk {disk} appears twice")
            if disk in in_pools:
                err(f"array: disk {disk} is also in a ZFS pool")
            seen.add(disk)
    if d.get("create_policy") not in POLICIES:
        err(f"array.create_policy: a MergerFS policy such as epmfs ({d.get('create_policy')!r})")
    if not re.match(r"^[0-9]{1,5}[MG]$", str(d.get("min_free"))):
        err(f"array.min_free: minimum free space per disk, like 50G ({d.get('min_free')!r})")
    users = {(c.get(k) or {}).get("user") for k in ("admin", "smb")}
    users |= {s.get("name") for s in c.get("services") or [] if isinstance(s, dict)}
    used = {x.get("use") for x in c.get("datasets") or [] if isinstance(x, dict)}
    shares = {(x.get("share") or {}).get("name") for x in c.get("datasets") or [] if isinstance(x, dict)}
    paths = set()
    for f in d.get("folders") or []:
        path = f.get("path")
        if not isinstance(path, str) or not FOLDER.match(path) or any(x in (".", "..") for x in path.split("/")):
            err(f"array.folders.path: invalid relative path {path!r} (example: media)")
            continue
        if path in paths:
            err(f"array.folders: {path} is repeated")
        paths.add(path)
        u = f.get("use")
        if u is not None:
            if u != "backup":
                err(f"array {path}: use can only be backup (Docker, VMs and events go on ZFS)")
            elif u in used:
                err(f"array {path}: use: backup is already taken by another dataset or folder")
            elif str((f.get("owner") or {}).get("mode", "")) not in ("700", "0700"):
                err(f"array {path}: the backup folder must have owner.mode \"0700\"")
            used.add(u)
        for sub in f.get("folders") or []:
            if not isinstance(sub, str) or not FOLDER.match(sub) or "/" in sub:
                err(f"array {path}: invalid folder {sub!r} (a name, no '/')")
        o = f.get("owner") or {}
        for k in ("user", "group"):
            if o.get(k) is not None:
                check_re(NAME, o[k], f"array {path}: owner.{k}")
        if o.get("mode") is not None and not MODE.match(str(o["mode"])):
            err(f"array {path}: owner.mode like \"0750\" (in quotes)")
        check_bool(o.get("acl"), f"array {path}: owner.acl")
        sh = f.get("share") or {}
        if sh:
            if check_re(SHARE, sh.get("name"), f"array {path}: share.name") and sh["name"] in shares:
                err(f"array {path}: shared folder {sh['name']} already exists elsewhere")
            shares.add(sh.get("name"))
            for su in sh.get("samba") or []:
                if check_re(NAME, su, f"array {path}: share.samba") and su not in users:
                    err(f"array {path}: share.samba uses {su!r}, which is not an account of the profile")


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EXCLUDE = re.compile(r"^[A-Za-z0-9_.@-]+(/[A-Za-z0-9_.@ -]+)*$")


def check_array_jobs(d):
    """array nightly jobs: deletion threshold of the parity sync and the weekly scrub (0.16)."""
    if not is_int(d.get("delete_threshold"), 0, 1000000):
        err("array.delete_threshold: how many deleted files hold back the sync (integer)")
    sc = d.get("scrub") or {}
    if not is_int(sc.get("percent"), 0, 100):
        err("array.scrub.percent: % of the blocks scrubbed each week, 0-100 (0 = never)")
    if not is_int(sc.get("older_days"), 0, 3650):
        err("array.scrub.older_days: only blocks scrubbed more than N days ago (integer)")
    if sc.get("weekday") not in WEEKDAYS:
        err(f"array.scrub.weekday: {', '.join(WEEKDAYS)}")


def check_backup(c):
    """backup + nightly: Borg copy of the fast pools to the `use: backup` folder (0.15)."""
    b = c.get("backup") or {}
    check_bool(b.get("enabled"), "backup.enabled")
    t = str((c.get("nightly") or {}).get("time"))
    if not re.match(r"^([01][0-9]|2[0-3]):[0-5][0-9]$", t):
        err(f"nightly.time: time like \"01:30\" ({t!r})")
    for d in c.get("datasets") or []:
        if isinstance(d, dict):
            check_bool(d.get("backup"), f"{d.get('path')}: backup")
    keep = b.get("keep") or {}
    for k in ("daily", "weekly", "monthly"):
        if not is_int(keep.get(k), 0, 1000):
            err(f"backup.keep.{k}: how many backups are kept (integer)")
    if not is_int(b.get("check_day"), 0, 28):
        err("backup.check_day: day of the month (1-28) for the full check; 0 = never")
    ex = b.get("exclude")
    if not isinstance(ex, list):
        err("backup.exclude: list (may be [])")
        ex = []
    for e in ex:
        if not isinstance(e, str) or not EXCLUDE.match(e) or ".." in e.split("/"):
            err(f"backup.exclude: invalid path {e!r} (example: flash/docker/plex/cache)")
    pw = b.get("passphrase")
    if pw is not None and (not isinstance(pw, str) or "\n" in pw or len(pw) < 12):
        err("backup.passphrase: text on one line of 12 characters or more (or null)")
    if b.get("enabled") is not True:
        return
    if all(isinstance(k, int) and k == 0 for k in keep.values()):
        err("backup.keep: keep at least one backup")
    roles = {p.get("name"): p.get("role") for p in c.get("pools") or [] if isinstance(p, dict)}
    if "fast" not in roles.values():
        err("backup: there is no fast pool (role: fast) to back up")
    where = [d.get("path") for d in c.get("datasets") or [] if isinstance(d, dict) and d.get("use") == "backup"]
    if (c.get("array") or {}).get("enabled") is True:
        where += [f"array {f.get('path')}" for f in c["array"].get("folders") or []
                  if isinstance(f, dict) and f.get("use") == "backup"]
    if len(where) != 1:
        err("backup: a folder with use: backup is needed (a dataset of a hard disk pool or an array folder)")
    elif not where[0].startswith("array ") and roles.get(where[0].split("/")[0]) == "fast":
        err(f"backup: {where[0]} is on the fast pool; the backup must go to other disks")


def check_events(c):
    """events: how many months of SpyTower events are kept."""
    ev = c.get("events") or {}
    if not isinstance(ev, dict):
        err("events: must be a map (keep_months)")
        return
    for k in ev:
        if k != "keep_months":
            err(f"events.{k} does not exist (only keep_months)")
    if not is_int(ev.get("keep_months", 12), 1, 120):
        err("events.keep_months: months kept, integer from 1 to 120")


def check_mail(c):
    """E-mail for alerts: addresses, SMTP server, port, encryption, password on one line."""
    m = c.get("mail") or {}
    to = m.get("to") or ""
    if to and not EMAIL.match(str(to)):
        err(f"mail.to: invalid e-mail address {to!r}")
    for key in ("user", "cc"):
        if m.get(key) and not EMAIL.match(str(m[key])):
            err(f"mail.{key}: invalid e-mail address {m[key]!r}")
    if not HOST.match(str(m.get("server", "smtp.gmail.com"))):
        err("mail.server: invalid server name")
    if not is_int(m.get("port", 587), 1, 65535):
        err("mail.port: integer from 1 to 65535")
    if m.get("tls", "starttls") not in ("none", "ssl", "starttls", "auto"):
        err("mail.tls: none, ssl, starttls o auto")
    pw = m.get("password")
    if pw is not None and (not isinstance(pw, str) or "\n" in pw or not pw.strip()):
        err("mail.password: text on a single line")


def main():
    """Run every check and report."""
    c = json.load(sys.stdin)
    check_structure(c, SCHEMA, "")
    if errors:   # wrong shape: the value checks would only repeat the same keys
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    check_base(c)
    check_accounts(c)
    check_pools(c)
    check_datasets(c)
    check_array(c)
    check_backup(c)
    check_events(c)
    check_mail(c)
    for e in errors:
        print(f"  - {e}")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
