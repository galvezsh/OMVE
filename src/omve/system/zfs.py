"""ZFS: pools and datasets (zpool/zfs commands; OMV only learns about them via discover)."""

import re

from omve.system import disks as disks_mod
from omve.system import proc

POOL = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
DATASET = re.compile(r"^[A-Za-z][A-Za-z0-9_.:/-]{0,250}$")
PROP = re.compile(r"^[a-z][a-z0-9_:@.]{0,80}$")
VALUE = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,200}$")


def _pool(p: str) -> str:
    """A pool name, checked."""
    if not POOL.match(p):
        raise ValueError(f"not a pool name: {p!r}")
    return p


def _ds(d: str) -> str:
    """A dataset path, checked."""
    if not DATASET.match(d) or ".." in d or d.endswith("/"):
        raise ValueError(f"not a dataset: {d!r}")
    return d


def _kv(k: str, v: str) -> str:
    """k=v, both checked."""
    if not PROP.match(k) or not VALUE.match(v):
        raise ValueError(f"bad property {k}={v}")
    return f"{k}={v}"


def pool_exists(pool: str) -> bool:
    """True when the pool is imported."""
    return proc.run(["zpool", "list", "-H", "-o", "name", _pool(pool)], check=False, quiet=True).rc == 0


def importable(pool: str, names: list[str]) -> str:
    """The numeric id of a pool with this name that `zpool import` offers and that lives only on the
    given by-id disks ("" = none): a pool of the same name on any other disk is not ours."""
    r = proc.run(["zpool", "import", "-d", str(disks_mod.BY_ID)], check=False, quiet=True)
    ours = {disks_mod.by_id(n) for n in names} - {None}
    for section in re.split(r"(?m)^\s*pool:\s*", r.out)[1:]:
        found = re.search(r"(?m)^\s*id:\s*(\d+)\s*$", section)
        if section.split("\n", 1)[0].strip() != pool or found is None:
            continue
        words = re.findall(r"(?m)^\s+(\S+)\s+[A-Z]+", section.split("config:")[-1])
        links = [disks_mod.BY_ID / w for w in words]
        used = {disks_mod.parent_disk(str(x.resolve())) for x in links if x.exists()}
        if used and used <= ours:
            return found.group(1)
    return ""


def import_pool(pool: str, pool_id: str) -> None:
    """zpool import by id, with by-id device names. -f: after a reinstall ZFS says that the pool belongs
    to another system; importable() already made sure that its disks are the profile's."""
    if not pool_id.isdigit():
        raise ValueError(f"not a pool id: {pool_id!r}")
    proc.run(["zpool", "import", "-f", "-d", str(disks_mod.BY_ID), pool_id, _pool(pool)], timeout=600)


def create_pool(pool: str, mountpoint: str, vdevs: list[tuple[str, list[str]]]) -> None:
    """zpool create with OMVE's settings; vdevs = [(type, [by-id names])], type stripe = no keyword."""
    argv = [
        "zpool",
        "create",
        "-o",
        "ashift=12",
        "-O",
        "compression=lz4",
        "-O",
        "atime=off",
        "-O",
        "xattr=sa",
        "-O",
        "acltype=posixacl",
        "-O",
        f"mountpoint={mountpoint}",
        _pool(pool),
    ]
    argv += vdev_args(vdevs)
    proc.run(argv, timeout=600)


def vdev_args(vdevs: list[tuple[str, list[str]]]) -> list[str]:
    """zpool arguments for vdevs (by-id paths)."""
    out: list[str] = []
    for kind, disks in vdevs:
        if kind != "stripe":
            out.append(kind)
        out += [f"/dev/disk/by-id/{d}" for d in disks]
    return out


def add_vdevs(pool: str, vdevs: list[tuple[str, list[str]]]) -> None:
    """zpool add (grow; cannot be undone)."""
    proc.run(["zpool", "add", _pool(pool), *vdev_args(vdevs)], timeout=600)


def status_devices(pool: str) -> str:
    """zpool status -P text of a pool ("" when it does not exist)."""
    return proc.run(["zpool", "status", "-P", _pool(pool)], check=False, quiet=True).out


def all_status() -> str:
    """zpool status -P of every pool."""
    return proc.run(["zpool", "status", "-P"], check=False, quiet=True).out


def health(pool: str) -> str:
    """Pool health (ONLINE, DEGRADED...) or ""."""
    return proc.run(["zpool", "list", "-H", "-o", "health", _pool(pool)], check=False, quiet=True).out.strip()


def pool_get(pool: str, prop: str) -> str:
    """A pool property value ("" when unknown)."""
    r = proc.run(["zpool", "get", "-H", "-o", "value", prop, _pool(pool)], check=False, quiet=True)
    return r.out.strip() if r.rc == 0 else ""


def pool_set(pool: str, prop: str, value: str) -> None:
    """zpool set prop=value."""
    proc.run(["zpool", "set", _kv(prop, value), _pool(pool)])


def exists(ds: str) -> bool:
    """True when the dataset exists."""
    return proc.run(["zfs", "list", "-H", "-o", "name", _ds(ds)], check=False, quiet=True).rc == 0


def get(ds: str, prop: str) -> str:
    """A dataset property value ("" when the dataset is missing)."""
    r = proc.run(["zfs", "get", "-H", "-o", "value", prop, _ds(ds)], check=False, quiet=True)
    return r.out.strip() if r.rc == 0 else ""


def create(ds: str, props: dict[str, str]) -> None:
    """zfs create -o k=v ... ds."""
    argv = ["zfs", "create"]
    for k, v in props.items():
        argv += ["-o", _kv(k, v)]
    proc.run([*argv, _ds(ds)])


def set_prop(ds: str, prop: str, value: str) -> None:
    """zfs set prop=value ds."""
    proc.run(["zfs", "set", _kv(prop, value), _ds(ds)])


def mounted(ds: str) -> bool:
    """True when the dataset is mounted."""
    return get(ds, "mounted") == "yes"


def datasets(pool: str) -> list[str]:
    """Every dataset of a pool."""
    r = proc.run(["zfs", "list", "-H", "-r", "-o", "name", _pool(pool)], check=False, quiet=True)
    return r.out.split() if r.rc == 0 else []


def get_bytes(ds: str, prop: str) -> int:
    """A size property in bytes (zfs get -Hp); 0 when unknown."""
    r = proc.run(["zfs", "get", "-Hp", "-o", "value", prop, ds], check=False, quiet=True)
    try:
        return int(r.out.strip())
    except ValueError:
        return 0
