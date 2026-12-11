"""The validated profile as frozen dataclasses (built from the normalized dicts of validate.py)."""

import dataclasses
import types
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Union, get_args, get_origin, get_type_hints

from omve.profile.secrets import Secrets


@dataclass(frozen=True)
class Admin:
    """The admin account (SSH with keys, sudo with password)."""

    user: str
    uid: int


@dataclass(frozen=True)
class Smb:
    """The Samba account."""

    user: str
    uid: int


@dataclass(frozen=True)
class Ssh:
    """SSH server settings."""

    port: int


@dataclass(frozen=True)
class Mail:
    """Where alerts go and how they are sent."""

    to: str
    user: str
    cc: str
    server: str
    port: int
    tls: str


@dataclass(frozen=True)
class Features:
    """Optional parts of the server."""

    docker: bool
    vms: bool
    dashboard: bool
    backup: bool


@dataclass(frozen=True)
class Kernel:
    """Proxmox kernel choice ("" = omv-extras default)."""

    pve_version: str


@dataclass(frozen=True)
class Memory:
    """Memory limits (None = automatic)."""

    arc_max_gib: int | None


@dataclass(frozen=True)
class System:
    """System-disk care and OMV writecache (logs in RAM, flushed daily)."""

    care: bool
    writecache: bool


@dataclass(frozen=True)
class Vms:
    """KVM settings."""

    shutdown_timeout: int


@dataclass(frozen=True)
class SystemImage:
    """Weekly image of the system disk."""

    method: str
    keep: int


@dataclass(frozen=True)
class Health:
    """Health settings."""

    system_image: SystemImage


@dataclass(frozen=True)
class Keep:
    """Borg prune policy."""

    daily: int
    weekly: int
    monthly: int


@dataclass(frozen=True)
class Backup:
    """Nightly backup settings."""

    time: str
    keep: Keep
    check_day: int
    exclude: tuple[str, ...]


@dataclass(frozen=True)
class Events:
    """SpyTower events history."""

    keep_months: int


@dataclass(frozen=True)
class Server:
    """server.yaml."""

    language: str
    admin: Admin
    smb: Smb
    ssh: Ssh
    mail: Mail | None
    features: Features
    kernel: Kernel
    memory: Memory
    system: System
    extra_packages: tuple[str, ...]
    vms: Vms
    health: Health
    backup: Backup
    events: Events


@dataclass(frozen=True)
class Vdev:
    """A ZFS vdev: type (stripe, mirror, raidzN) and its disks (by-id names)."""

    type: str
    disks: tuple[str, ...]


@dataclass(frozen=True)
class Fast:
    """The SSD/NVMe tier (always ZFS)."""

    pool: str
    mountpoint: str
    vdevs: tuple[Vdev, ...]
    import_: bool
    wipe: bool


@dataclass(frozen=True)
class Scrub:
    """SnapRAID scrub settings (array)."""

    percent: int
    older_days: int
    weekday: str


@dataclass(frozen=True)
class Hdd:
    """The hard-disk tier: zfs (vdevs, import_) or array (data, parity, mergerfs and SnapRAID settings)."""

    type: str
    name: str
    mountpoint: str
    spindown_minutes: int
    wipe: bool
    vdevs: tuple[Vdev, ...] = ()
    import_: bool = True
    data: tuple[str, ...] = ()
    parity: tuple[str, ...] = ()
    create_policy: str = ""
    min_free: str = ""
    delete_threshold: int = 0
    scrub: Scrub | None = None


@dataclass(frozen=True)
class Backups:
    """Where the Borg copy and the system image go (disk: array data disk)."""

    on: str
    disk: str | None


@dataclass(frozen=True)
class Owner:
    """Owner and mode of a folder."""

    user: str
    group: str
    mode: str
    acl: bool


@dataclass(frozen=True)
class Share:
    """OMV shared folder (and Samba share when smb)."""

    name: str
    smb: bool


@dataclass(frozen=True)
class Snapshots:
    """ZFS snapshots to keep per period."""

    hourly: int
    daily: int
    weekly: int
    monthly: int


@dataclass(frozen=True)
class Folder:
    """A folder shared by people."""

    path: str
    on: str
    subfolders: tuple[str, ...]
    owner: Owner
    share: Share | None
    snapshots: Snapshots | None
    zfs: tuple[tuple[str, str], ...]
    backup: bool


@dataclass(frozen=True)
class Storage:
    """storage.yaml."""

    fast: Fast
    hdd: Hdd | None
    backups: Backups
    folders: tuple[Folder, ...]


@dataclass(frozen=True)
class Account:
    """A locked service account (no password, no shell)."""

    name: str
    uid: int
    groups: tuple[str, ...]


@dataclass(frozen=True)
class AppFolder:
    """A folder of an app under <fast>/apps/<app>/ (dataset = own child dataset)."""

    path: str
    dataset: bool
    backup: bool
    snapshots: Snapshots | None
    owner: str
    mode: str
    zfs: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class App:
    """apps/<name>/: app.yaml plus the parsed compose.yaml."""

    name: str
    account: Account
    accounts: tuple[Account, ...]
    folders: tuple[AppFolder, ...]
    snapshots: Snapshots
    needs_hdd: bool
    env: tuple[tuple[str, str | int], ...]
    secrets: tuple[str, ...]
    secret_files: tuple[str, ...]
    devices: tuple[str, ...]
    privileged: bool
    compose: Mapping[str, Any] = field(default_factory=dict, compare=False, hash=False)

    def secret_key(self, name: str) -> str:
        """Key in secrets.env for one of this app's secrets: <APP>_<NAME> (app upper, - -> _)."""
        return f"{self.name.upper().replace('-', '_')}_{name}"


@dataclass(frozen=True)
class Profile:
    """The whole validated profile."""

    root: str
    server: Server
    storage: Storage
    apps: tuple[App, ...]
    keys: tuple[str, ...]
    secrets: Secrets = field(compare=False, hash=False)
    warnings: tuple[str, ...] = ()


HDD_ZFS_ONLY = ("vdevs", "import")
HDD_ARRAY_ONLY = ("data", "parity", "create_policy", "min_free", "delete_threshold", "scrub")


def _convert(tp: Any, value: Any) -> Any:
    """Convert a normalized value to the annotated type (dataclasses, tuples, optionals)."""
    if value is None:
        return None
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        inner = [a for a in get_args(tp) if dataclasses.is_dataclass(a)]
        return build(inner[0], value) if inner else value
    if dataclasses.is_dataclass(tp):
        return build(tp, value)  # type: ignore[arg-type]
    if origin is tuple:
        args = get_args(tp)
        items = list(value.items()) if isinstance(value, dict) else value
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_convert(args[0], v) for v in items)
        return tuple(items)
    return value


def build[T](cls: type[T], data: Mapping[str, Any]) -> T:
    """Build a dataclass from a dict (key `import` fills field `import_`); missing keys use defaults."""
    hints = get_type_hints(cls)
    kwargs = {}
    for f in dataclasses.fields(cls):  # type: ignore[arg-type]
        key = f.name.removesuffix("_")
        if key in data:
            kwargs[f.name] = _convert(hints[f.name], data[key])
    return cls(**kwargs)


def _plain(value: Any) -> Any:
    """Dataclasses/tuples -> dicts/lists for printing (import_ -> import, pairs -> mapping)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name.removesuffix("_"): _plain(getattr(value, f.name))
            for f in dataclasses.fields(value)
            if f.name not in ("compose", "secrets", "warnings")
        }
    if isinstance(value, tuple):
        if value and all(isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], str) for v in value):
            return {k: _plain(v) for k, v in value}
        return [_plain(v) for v in value]
    return value


def effective(profile: Profile) -> dict[str, Any]:
    """The effective profile (defaults included) for `omve profile`; secrets shown as ***."""
    out = _plain(profile)
    hdd = out["storage"]["hdd"]
    if hdd is not None:
        unused = HDD_ARRAY_ONLY if hdd["type"] == "zfs" else HDD_ZFS_ONLY
        out["storage"]["hdd"] = {k: v for k, v in hdd.items() if k not in unused}
    out["secrets"] = {name: "***" for name in sorted(profile.secrets)}
    return out
