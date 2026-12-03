#!/usr/bin/env python3
"""Check the merged OMVE configuration (profiles/defaults.yaml + the profile) before anything changes.

Reads the configuration as JSON on stdin. Prints one line per problem (in Spanish, for the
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
        err(f"{what}: valor no válido {v!r}")
        return False
    return True


def check_path_safe(v, what):
    """No '.' or '..' components in a path."""
    if isinstance(v, str) and any(p in (".", "..") for p in v.split("/")):
        err(f"{what}: la ruta no puede contener '.' ni '..' ({v!r})")


def check_bool(v, what):
    """The value, when given, must be true or false."""
    if v is not None and not isinstance(v, bool):
        err(f"{what}: debe ser true o false ({v!r})")


def check_base(c):
    """System, memory and system disk settings."""
    k = (c.get("kernel") or {}).get("pve_version") or ""
    if k and not re.match(r"^[6-9]\.[0-9]{1,2}$", str(k)):
        err(f"kernel.pve_version: versión no válida {k!r} (ejemplo: 6.17)")
    for key in ("tools", "plugins"):
        for p in c.get(key) or []:
            check_re(PKG, p, key)
    if c.get("hw_packages", "auto") not in ("auto", "no"):
        err("hw_packages: debe ser auto o no")
    mem = c.get("memory") or {}
    if mem.get("arc_max_gib") is not None and not is_int(mem.get("arc_max_gib"), 1, 4096):
        err("memory.arc_max_gib: número entero de GiB (o null)")
    if not is_int(mem.get("zram_percent", 50), 1, 200):
        err("memory.zram_percent: entero entre 1 y 200")
    if "usb" in c:
        err("usb: ahora se llama system (care: true/false, journal_max, writecache_flush_daily)")
    sysd = c.get("system") or {}
    check_bool(sysd.get("care"), "system.care")
    if not re.match(r"^[0-9]{1,5}[KMG]$", str(sysd.get("journal_max", "64M"))):
        err("system.journal_max: tamaño como 64M")
    check_bool(sysd.get("writecache_flush_daily"), "system.writecache_flush_daily")
    check_mirror(c, sysd.get("mirror") or {})
    port = (c.get("ssh") or {}).get("port", 22)
    if not is_int(port, 1, 65535):
        err("ssh.port: entero entre 1 y 65535")
    if not is_int((c.get("virtualization") or {}).get("shutdown_timeout", 60), 10, 600):
        err("virtualization.shutdown_timeout: segundos entre 10 y 600")
    langs = ("auto", "es", "en", "pt", "fr", "de", "it")
    if c.get("language", "auto") not in langs:
        err("language: auto, es, en, pt, fr, de o it")


def every_minutes(v):
    """Minutes of an interval like 15m or 1h (None when the format is wrong)."""
    m = re.match(r"^([0-9]{1,4})([mh])$", str(v))
    return None if not m else int(m.group(1)) * (60 if m.group(2) == "h" else 1)


def check_mirror(c, m):
    """system.mirror: a by-id disk name (or null) that is not in a pool, the interval, warn."""
    disk = m.get("disk")
    if disk is not None and check_re(DISK, disk, "system.mirror.disk"):
        for p in c.get("pools") or []:
            for vdev in (p or {}).get("create") or []:
                if isinstance(vdev, dict) and any(disk in (d or []) for d in vdev.values()):
                    err(f"system.mirror.disk: {disk} ya está en el pool {p.get('name')}")
    mins = every_minutes(m.get("every", "1h"))
    if mins is None or not 15 <= mins <= 1440:
        err("system.mirror.every: entre 15m y 24h (ejemplos: 30m, 1h, 6h)")
    check_bool(m.get("warn"), "system.mirror.warn")


def check_accounts(c):
    """Admin, Samba user, media group, ID ranges and service accounts."""
    for key in ("admin", "smb"):
        a = c.get(key) or {}
        check_re(NAME, a.get("user"), f"{key}.user")
        if not is_int(a.get("uid"), 1000, 59999):
            err(f"{key}.uid: entero entre 1000 y 59999")
    for k in (c.get("admin") or {}).get("ssh_keys") or []:
        if not isinstance(k, str) or "\n" in k.strip():
            err("admin.ssh_keys: cada clave en una sola línea")
    g = c.get("media_group") or {}
    check_re(NAME, g.get("name"), "media_group.name")
    if not is_int(g.get("gid"), 1000, 59999):
        err("media_group.gid: entero entre 1000 y 59999")
    for r in c.get("id_ranges") or []:
        if not (isinstance(r, dict) and is_int(r.get("first"), 1000, 59999)
                and is_int(r.get("last"), 1000, 59999) and r["first"] <= r["last"]):
            err(f"id_ranges: rango no válido {r!r}")
    for s in c.get("services") or []:
        if not isinstance(s, dict):
            err(f"services: entrada no válida {s!r}")
            continue
        check_re(NAME, s.get("name"), "services.name")
        if not is_int(s.get("uid"), 1000, 59999):
            err(f"services {s.get('name')!r}: uid entero entre 1000 y 59999")
        for grp in s.get("groups") or []:
            check_re(NAME, grp, f"services {s.get('name')!r}: grupo")


def check_pools(c):
    """Pools: names, mountpoints, disks, rebuild flags and spin-down."""
    names = []
    if not is_int((c.get("disks") or {}).get("spindown_minutes", 20), 0, 330):
        err("disks.spindown_minutes: minutos entre 0 (nunca) y 330")
    for p in c.get("pools") or []:
        if not isinstance(p, dict):
            err(f"pools: entrada no válida {p!r}")
            continue
        n = p.get("name")
        if not check_re(POOL, n, "pools.name"):
            continue
        if n in names:
            err(f"pools: el pool {n} está repetido")
        names.append(n)
        if p.get("mountpoint") is not None and check_re(MOUNT, p["mountpoint"], f"pool {n}: mountpoint"):
            check_path_safe(p["mountpoint"], f"pool {n}: mountpoint")
            if p["mountpoint"] in ("/", "/boot", "/etc", "/usr", "/var", "/root", "/home"):
                err(f"pool {n}: mountpoint {p['mountpoint']} es una carpeta del sistema")
        check_bool(p.get("import"), f"pool {n}: import")
        check_bool(p.get("wipe"), f"pool {n}: wipe")
        if p.get("spindown_minutes") is not None and not is_int(p["spindown_minutes"], 0, 330):
            err(f"pool {n}: spindown_minutes entre 0 (nunca) y 330")
        if p.get("role") not in (None, "bulk", "fast"):
            err(f"pool {n}: role debe ser bulk o fast")
        seen = set()
        for vdev in p.get("create") or []:
            if not (isinstance(vdev, dict) and len(vdev) == 1):
                err(f"pool {n}: cada elemento de create es {{tipo: [discos]}}")
                continue
            t, disks = next(iter(vdev.items()))
            if t in EXTRA_VDEVS:
                err(f"pool {n}: OMVE no crea vdevs {t}; añádelo a mano después (zpool add)")
                continue
            if t not in VDEV_TYPES:
                err(f"pool {n}: tipo de vdev no válido {t!r} (stripe, mirror, raidz1, raidz2, raidz3)")
                continue
            if not isinstance(disks, list) or len(disks) < VDEV_TYPES[t]:
                err(f"pool {n}: el vdev {t} necesita al menos {VDEV_TYPES[t]} disco(s)")
                continue
            for d in disks:
                if check_re(DISK, d, f"pool {n}: disco") and d in seen:
                    err(f"pool {n}: el disco {d} está repetido")
                seen.add(d)
    return names


def check_datasets(c):
    """Datasets: path, properties, use, folders, owner, share and snapshots."""
    users = {(c.get(k) or {}).get("user") for k in ("admin", "smb")}
    users |= {s.get("name") for s in c.get("services") or [] if isinstance(s, dict)}
    uses, paths = {}, set()
    for d in c.get("datasets") or []:
        if not isinstance(d, dict):
            err(f"datasets: entrada no válida {d!r}")
            continue
        path = d.get("path")
        parts = path.split("/") if isinstance(path, str) else []
        if (len(parts) < 2 or not POOL.match(parts[0])
                or not all(DS_PART.match(x) and x not in (".", "..") for x in parts[1:])):
            err(f"datasets.path: ruta no válida {path!r} (ejemplo: tank/media)")
            continue
        if path in paths:
            err(f"datasets: {path} está repetido")
        paths.add(path)
        for k, v in (d.get("properties") or {}).items():
            check_re(PROP, k, f"{path}: propiedad")
            check_re(PROP_VALUE, str(v), f"{path}: valor de {k}")
        u = d.get("use")
        if u is not None:
            if u not in USES:
                err(f"{path}: use debe ser uno de {', '.join(sorted(USES))}")
            elif u in uses:
                err(f"{path}: use: {u} ya lo tiene {uses[u]} (solo uno por uso)")
            uses[u] = path
        for f in d.get("folders") or []:
            if (not isinstance(f, str) or not f or "/" in f or f in (".", "..")
                    or f.startswith("-") or any(ch in f for ch in "\n\t\0")):
                err(f"{path}: carpeta no válida {f!r} (un nombre, sin '/')")
        o = d.get("owner") or {}
        for k in ("user", "group"):
            if o.get(k) is not None:
                check_re(NAME, o[k], f"{path}: owner.{k}")
        if o.get("mode") is not None and not MODE.match(str(o["mode"])):
            err(f"{path}: owner.mode como \"0750\" (entre comillas)")
        check_bool(o.get("acl"), f"{path}: owner.acl")
        sh = d.get("share") or {}
        if sh:
            check_re(SHARE, sh.get("name"), f"{path}: share.name")
            for su in sh.get("samba") or []:
                if check_re(NAME, su, f"{path}: share.samba") and su not in users:
                    err(f"{path}: share.samba usa {su!r}, que no es una cuenta del perfil")
        sn = d.get("snapshots") or {}
        for k, v in sn.items():
            if k == "recursive":
                check_bool(v, f"{path}: snapshots.recursive")
            elif k not in SNAP_UNITS:
                err(f"{path}: snapshots.{k} no existe (hourly, daily, weekly, monthly)")
            elif not is_int(v, 1, 1000):
                err(f"{path}: snapshots.{k} es cuántas se guardan (entero)")
    for u, why in (("backup", "de copias debe tener owner.mode \"0700\" (guarda todo el sistema)"),
                   ("events", "de eventos debe tener owner.mode \"0700\" (guarda usuarios e IPs)")):
        if uses.get(u):
            mode = str(next(d for d in c["datasets"] if d.get("path") == uses[u]).get("owner", {}).get("mode", ""))
            if mode not in ("700", "0700"):
                err(f"{uses[u]}: el dataset {why}")
    sb = (c.get("health") or {}).get("system_backup") or {}
    if sb.get("method", "dd") not in ("dd", "ddfull", "fsarchiver", "borg", "rsync"):
        err("health.system_backup.method: dd, ddfull, fsarchiver, borg o rsync")
    if not is_int(sb.get("keep", 4), 1, 100):
        err("health.system_backup.keep: cuántas copias se guardan (entero)")


def check_events(c):
    """events: how many months of SpyTower events are kept."""
    ev = c.get("events") or {}
    if not isinstance(ev, dict):
        err("events: debe ser un mapa (keep_months)")
        return
    for k in ev:
        if k != "keep_months":
            err(f"events.{k} no existe (solo keep_months)")
    if not is_int(ev.get("keep_months", 12), 1, 120):
        err("events.keep_months: meses que se guardan, entero entre 1 y 120")


def check_mail(c):
    """E-mail for alerts: addresses, SMTP server, port, encryption, password on one line."""
    m = c.get("mail") or {}
    to = m.get("to") or ""
    if to and not EMAIL.match(str(to)):
        err(f"mail.to: dirección de correo no válida {to!r}")
    for key in ("user", "cc"):
        if m.get(key) and not EMAIL.match(str(m[key])):
            err(f"mail.{key}: dirección de correo no válida {m[key]!r}")
    if not HOST.match(str(m.get("server", "smtp.gmail.com"))):
        err("mail.server: nombre de servidor no válido")
    if not is_int(m.get("port", 587), 1, 65535):
        err("mail.port: entero entre 1 y 65535")
    if m.get("tls", "starttls") not in ("none", "ssl", "starttls", "auto"):
        err("mail.tls: none, ssl, starttls o auto")
    pw = m.get("password")
    if pw is not None and (not isinstance(pw, str) or "\n" in pw or not pw.strip()):
        err("mail.password: texto en una sola línea")


def main():
    """Run every check and report."""
    c = json.load(sys.stdin)
    check_base(c)
    check_accounts(c)
    check_pools(c)
    check_datasets(c)
    check_events(c)
    check_mail(c)
    for e in errors:
        print(f"  - {e}")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
