"""Profile schema: the keys of server.yaml, storage.yaml and app.yaml, their types, defaults and
checks, plus the walker that turns a parsed file into a normalized dict and a list of problems."""

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from omve.errors import (
    E_PROFILE_MISSING,
    E_PROFILE_UNKNOWN,
    E_PROFILE_VALUE,
    Problem,
)

# --- validation regexes (profile.md) ------------------------------------------------------------
NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
POOL = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
DISK = re.compile(r"^[A-Za-z0-9_.:+-]{1,200}$")
MOUNT = re.compile(r"^/[A-Za-z0-9_.:+/-]*$")
SHARE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
PKG = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,100}$")
PROP = re.compile(r"^[a-z][a-z0-9_:.]{0,63}$")
PROP_VALUE = re.compile(r"^[A-Za-z0-9_.:,+/=@-]{1,200}$")
MODE = re.compile(r"^[0-7]{3,4}$")
EMAIL = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252}[A-Za-z0-9])?$")
TIER = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,7}$")
FOLDER = re.compile(r"^[A-Za-z0-9_.-]{1,64}(/[A-Za-z0-9_.-]{1,64}){0,4}$")
EXCLUDE = re.compile(r"^[A-Za-z0-9_.@-]+(/[A-Za-z0-9_.@ -]+)*$")
PVE = re.compile(r"^[6-9]\.[0-9]{1,2}$")
TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
SIZE = re.compile(r"^[0-9]+[KMGT]$")
APP = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
ENVKEY = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
DEVICE = re.compile(r"^/dev/[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")
FORBIDDEN_MOUNTS = (
    "/",
    "/boot",
    "/etc",
    "/usr",
    "/var",
    "/srv",
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/root",
    "/home",
)
MERGERFS_POLICIES = (
    "epmfs",
    "eplfs",
    "eplus",
    "epff",
    "epall",
    "eprand",
    "eppfrd",
    "mfs",
    "lfs",
    "lus",
    "ff",
    "all",
    "rand",
    "pfrd",
    "newest",
    "msplfs",
    "mspmfs",
    "msplus",
    "mspff",
)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
VDEV_MIN = {"stripe": 1, "mirror": 2, "raidz1": 2, "raidz2": 3, "raidz3": 4}
VDEV_LATER = ("cache", "log", "special", "spare", "dedup")

REQUIRED = object()  # default: the key must be given
ABSENT = object()  # default: an optional section that stays None when left out


@dataclass(frozen=True)
class Key:
    """One key of the schema: kind (str, int, bool, enum, list, map, dict), default and checks."""

    kind: str
    default: Any = REQUIRED
    pattern: re.Pattern[str] | None = None
    choices: tuple[Any, ...] = ()
    lo: int | None = None
    hi: int | None = None
    items: "Key | None" = None
    min_items: int = 0
    max_items: int | None = None
    fields: dict[str, "Key"] = field(default_factory=dict)
    check: Callable[[Any], str | None] | None = None
    nullable: bool = False
    mode_like: bool = False  # accepts an int that reads as a mode (2770 -> "2770")


def Str(pattern: re.Pattern[str] | None = None, default: Any = REQUIRED, **kw: Any) -> Key:
    """A string key."""
    return Key("str", default, pattern=pattern, **kw)


def Int(lo: int, hi: int, default: Any = REQUIRED, **kw: Any) -> Key:
    """An integer key in [lo, hi]."""
    return Key("int", default, lo=lo, hi=hi, **kw)


def Bool(default: Any = REQUIRED) -> Key:
    """A boolean key (true/false only)."""
    return Key("bool", default)


def OneOf(*choices: Any, default: Any = REQUIRED) -> Key:
    """A key with a fixed set of values."""
    return Key("enum", default, choices=tuple(choices))


def ListOf(item: Key, default: Any = REQUIRED, min_items: int = 0, max_items: int | None = None) -> Key:
    """A list key."""
    return Key("list", default, items=item, min_items=min_items, max_items=max_items)


def Map(fields: dict[str, Key], default: Any = None, **kw: Any) -> Key:
    """A mapping with known keys; default None = filled from the children's defaults."""
    return Key("map", default, fields=fields, **kw)


def DictOf(key: Key, value: Key, default: Any = REQUIRED) -> Key:
    """A free mapping (keys and values checked by pattern), e.g. ZFS properties."""
    return Key("dict", default, items=value, fields={"*": key})


def _mount_check(value: str) -> str | None:
    """Extra mountpoint rules: no '..', not a system directory."""
    if ".." in value.split("/"):
        return "must not contain '..'"
    if value.rstrip("/") in FORBIDDEN_MOUNTS or value == "/":
        return "is a system directory"
    return None


def _folder_check(value: str) -> str | None:
    """Extra folder rules: no '.' or '..' parts."""
    return "must not contain '.' or '..' parts" if any(p in (".", "..") for p in value.split("/")) else None


def _keep_check(value: dict[str, int]) -> str | None:
    """backup.keep needs at least one copy."""
    return None if sum(value.values()) > 0 else "keeps nothing: at least one of daily/weekly/monthly > 0"


SNAPSHOTS = Map({k: Int(0, 1000, 0) for k in ("hourly", "daily", "weekly", "monthly")}, default=ABSENT)
ZFS_PROPS = DictOf(Str(PROP), Str(PROP_VALUE), default=ABSENT)

SERVER = Map(
    {
        "language": OneOf("auto", "es", "en", "pt", "fr", "de", "it", default="auto"),
        "admin": Map({"user": Str(NAME), "uid": Int(1000, 1999, 1000)}, default=REQUIRED),
        "smb": Map({"user": Str(NAME), "uid": Int(1000, 1999, 1001)}, default=REQUIRED),
        "ssh": Map({"port": Int(1, 65535, 22)}),
        "mail": Map(
            {
                "to": Str(EMAIL),
                "user": Str(EMAIL, default=None),
                "cc": Str(
                    default="",
                    check=lambda v: None if v == "" or EMAIL.match(v) else "must be '' or an e-mail",
                ),
                "server": Str(HOST, default="smtp.gmail.com"),
                "port": Int(1, 65535, 587),
                "tls": OneOf("none", "ssl", "starttls", default="starttls"),
            },
            default=ABSENT,
        ),
        "features": Map({k: Bool(True) for k in ("docker", "vms", "dashboard", "backup")}),
        "kernel": Map(
            {
                "pve_version": Str(
                    default="", check=lambda v: None if v == "" or PVE.match(v) else "must be '' or like 6.17"
                )
            }
        ),
        "memory": Map({"arc_max_gib": Int(1, 1024, None, nullable=True)}),
        "system": Map({"care": Bool(True), "writecache": OneOf(True, False, default=False)}),
        "extra_packages": ListOf(Str(PKG), default=[]),
        "vms": Map({"shutdown_timeout": Int(10, 600, 60)}),
        "health": Map(
            {
                "system_image": Map(
                    {
                        "method": OneOf("dd", "ddfull", "fsarchiver", "borg", "rsync", default="fsarchiver"),
                        "keep": Int(1, 52, 4),
                    }
                )
            }
        ),
        "backup": Map(
            {
                "time": Str(TIME, default="01:30"),
                "keep": Map(
                    {"daily": Int(0, 365, 7), "weekly": Int(0, 365, 4), "monthly": Int(0, 365, 6)},
                    check=_keep_check,
                ),
                "check_day": Int(0, 28, 1),
                "exclude": ListOf(Str(EXCLUDE), default=[]),
            }
        ),
        "events": Map({"keep_months": Int(1, 120, 12)}),
    },
    default=REQUIRED,
)

VDEVS = ListOf(Key("vdev"), min_items=1)
STORAGE = Map(
    {
        "fast": Map(
            {
                "pool": Str(POOL),
                "mountpoint": Str(MOUNT, default=None, check=_mount_check),
                "vdevs": VDEVS,
                "import": Bool(True),
                "wipe": Bool(False),
            },
            default=REQUIRED,
        ),
        "hdd": Key("hdd", ABSENT),  # checked by validate.py: fields depend on `type`
        "backups": Map({"on": OneOf("hdd", "fast", default=None), "disk": Str(DISK, default=None)}),
        "folders": ListOf(
            Map(
                {
                    "path": Str(FOLDER, check=_folder_check),
                    "on": OneOf("fast", "hdd", default=None),
                    "subfolders": ListOf(Str(FOLDER, check=_folder_check), default=[]),
                    "owner": Map(
                        {
                            "user": Str(NAME, default="root"),
                            "group": Str(NAME, default="root"),
                            "mode": Str(MODE, default="0755", mode_like=True),
                            "acl": Bool(False),
                        }
                    ),
                    "share": Map({"name": Str(SHARE), "smb": Bool(False)}, default=ABSENT),
                    "snapshots": SNAPSHOTS,
                    "zfs": ZFS_PROPS,
                    "backup": Bool(None),
                }
            ),
            default=[],
        ),
    },
    default=REQUIRED,
)

HDD_COMMON = {
    "type": OneOf("array", "zfs"),
    "mountpoint": Str(MOUNT, default=None, check=_mount_check),
    "spindown_minutes": Int(0, 1440, 20),
    "wipe": Bool(False),
}
HDD_ZFS = Map(HDD_COMMON | {"name": Str(POOL), "vdevs": VDEVS, "import": Bool(True)}, default=REQUIRED)
HDD_ARRAY = Map(
    HDD_COMMON
    | {
        "name": Str(TIER),
        "data": ListOf(Str(DISK), min_items=1),
        "parity": ListOf(Str(DISK), min_items=1, max_items=2),
        "create_policy": OneOf(*MERGERFS_POLICIES, default="epmfs"),
        "min_free": Str(SIZE, default="50G"),
        "delete_threshold": Int(0, 100000, 50),
        "scrub": Map(
            {
                "percent": Int(1, 100, 12),
                "older_days": Int(0, 365, 10),
                "weekday": OneOf(*WEEKDAYS, default="sun"),
            }
        ),
    },
    default=REQUIRED,
)

ACCOUNT = Map(
    {"name": Str(NAME), "uid": Int(2000, 2299), "groups": ListOf(Str(NAME), default=[])}, default=REQUIRED
)
APP_YAML = Map(
    {
        "account": ACCOUNT,
        "accounts": ListOf(ACCOUNT, default=[]),
        "folders": ListOf(
            Map(
                {
                    "path": Str(FOLDER, check=_folder_check),
                    "dataset": Bool(False),
                    "backup": Bool(True),
                    "snapshots": SNAPSHOTS,
                    "owner": Str(NAME, default=None),
                    "mode": Str(MODE, default="0750", mode_like=True),
                    "zfs": ZFS_PROPS,
                }
            ),
            default=[],
        ),
        "snapshots": Map(
            {k: Int(0, 1000, 0) for k in ("hourly", "daily", "weekly", "monthly")},
            default={"hourly": 0, "daily": 7, "weekly": 0, "monthly": 0},
        ),
        "needs_hdd": Bool(False),
        "env": DictOf(Str(ENVKEY), Key("scalar"), default={}),
        "secrets": ListOf(Str(ENVKEY), default=[]),
        "secret_files": ListOf(Str(ENVKEY), default=[]),
        "devices": ListOf(Str(DEVICE), default=[]),
        "privileged": Bool(False),
    },
    default=REQUIRED,
)

RESERVED_TOP = ("docker", "apps", "vms", "omve", "backups")

# Keys (file, dotted path) and values (file, "path=value") taken out of the profile, with the text
# that tells the owner what to do; checked before the generic "unknown key" / "must be one of".
REMOVED: dict[tuple[str, str], str] = {
    ("server.yaml", "docker"): "removed in 0.20: Docker always keeps its data on the system disk "
    "(/var/lib/docker); delete this key",
    ("server.yaml", "system.writecache=auto"): "auto was removed in 0.20: use false (recommended "
    "for an SSD) or true",
}


class Walker:
    """Walks a parsed YAML value against a Key, collecting problems for one file."""

    def __init__(self, file: str, problems: list[Problem]) -> None:
        """Problems are appended to the given list."""
        self.file = file
        self.problems = problems

    def problem(self, key: str, code: str, text: str) -> None:
        """Record a problem at a dotted key."""
        self.problems.append(Problem(self.file, key, code, text))

    def walk(self, value: Any, key: Key, where: str) -> Any:
        """Normalized value (defaults filled) or None when invalid."""
        if value is None and key.nullable:
            return None
        handler = getattr(self, f"_{key.kind}")
        return handler(value, key, where)

    def fill(self, key: Key, where: str) -> Any:
        """Value for a key that was left out."""
        if key.default is REQUIRED:
            self.problem(where, E_PROFILE_MISSING, "is required")
            return None
        if key.default is ABSENT:
            return None
        if key.default is None and key.kind == "map":
            return self.walk({}, key, where)
        return key.default

    def _wrong(self, where: str, want: str, value: Any) -> None:
        """Record a wrong-type problem."""
        hint = ""
        if want == "true or false" and isinstance(value, str):
            hint = " (write true or false, not yes/no or quoted text)"
        elif want == "text" and isinstance(value, int):
            hint = " (put it in quotes)"
        self.problem(where, E_PROFILE_VALUE, f"must be {want}, not {value!r}{hint}")

    def _extra(self, value: Any, key: Key, where: str) -> Any:
        """Run the key's own check."""
        if key.check is not None and value is not None:
            text = key.check(value)
            if text:
                self.problem(where, E_PROFILE_VALUE, f"{value!r} {text}")
                return None
        return value

    def _str(self, value: Any, key: Key, where: str) -> Any:
        """A string matching the key's pattern."""
        if key.mode_like and isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str):
            self._wrong(where, "text", value)
            return None
        if key.pattern is not None and not key.pattern.match(value):
            self.problem(where, E_PROFILE_VALUE, f"{value!r} is not valid here")
            return None
        return self._extra(value, key, where)

    def _int(self, value: Any, key: Key, where: str) -> Any:
        """An integer in range."""
        if not isinstance(value, int) or isinstance(value, bool):
            self._wrong(where, "a whole number", value)
            return None
        if (key.lo is not None and value < key.lo) or (key.hi is not None and value > key.hi):
            self.problem(where, E_PROFILE_VALUE, f"{value} is out of range {key.lo}-{key.hi}")
            return None
        return self._extra(value, key, where)

    def _bool(self, value: Any, key: Key, where: str) -> Any:
        """A real YAML boolean."""
        if not isinstance(value, bool):
            self._wrong(where, "true or false", value)
            return None
        return value

    def _enum(self, value: Any, key: Key, where: str) -> Any:
        """One of the choices (booleans and strings never mix)."""
        if not any(value == c and type(value) is type(c) for c in key.choices):
            if isinstance(value, str) and (text := REMOVED.get((self.file, f"{where}={value}"))):
                self.problem(where, E_PROFILE_VALUE, text)
                return None
            shown = ", ".join(str(c).lower() if isinstance(c, bool) else str(c) for c in key.choices)
            self.problem(where, E_PROFILE_VALUE, f"{value!r} must be one of: {shown}")
            return None
        return value

    def _scalar(self, value: Any, key: Key, where: str) -> Any:
        """A string or an integer (app env values)."""
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            self._wrong(where, "text or a whole number", value)
            return None
        return value

    def _list(self, value: Any, key: Key, where: str) -> Any:
        """A list whose items match the item key."""
        if not isinstance(value, list):
            self._wrong(where, "a list", value)
            return None
        if len(value) < key.min_items or (key.max_items is not None and len(value) > key.max_items):
            most = f"-{key.max_items}" if key.max_items is not None else " or more"
            self.problem(where, E_PROFILE_VALUE, f"needs {key.min_items}{most} items, has {len(value)}")
            return None
        assert key.items is not None
        out = [self.walk(v, key.items, f"{where}[{i}]") for i, v in enumerate(value)]
        return self._extra(out, key, where)

    def _map(self, value: Any, key: Key, where: str) -> Any:
        """A mapping with known keys: removed and unknown ones reported, defaults filled."""
        if value is None:
            value = {}
        if not isinstance(value, dict):
            self._wrong(where, "a mapping", value)
            return None
        out: dict[str, Any] = {}
        known = list(key.fields)
        for name in value:
            if str(name) not in key.fields:
                here = self.join(where, str(name))
                if (text := REMOVED.get((self.file, here))) is not None:
                    self.problem(here, E_PROFILE_UNKNOWN, text)
                    continue
                close = difflib.get_close_matches(str(name), known, n=1)
                tip = f" (did you mean {close[0]}?)" if close else f" (known: {', '.join(known)})"
                self.problem(self.join(where, str(name)), E_PROFILE_UNKNOWN, f"unknown key{tip}")
        for name, sub in key.fields.items():
            here = self.join(where, name)
            out[name] = self.walk(value[name], sub, here) if name in value else self.fill(sub, here)
        return self._extra(out, key, where)

    def _dict(self, value: Any, key: Key, where: str) -> Any:
        """A free mapping: every key and value checked by pattern."""
        if not isinstance(value, dict):
            self._wrong(where, "a mapping", value)
            return None
        assert key.items is not None
        out = {}
        for name, item in value.items():
            here = self.join(where, str(name))
            if self._str(name, key.fields["*"], here) is not None:
                out[name] = self.walk(item, key.items, here)
        return out

    def _vdev(self, value: Any, key: Key, where: str) -> Any:
        """A ZFS vdev: exactly one of stripe/mirror/raidzN with enough disks."""
        if not isinstance(value, dict) or len(value) != 1:
            self.problem(where, E_PROFILE_VALUE, "must be one entry like {mirror: [disk1, disk2]}")
            return None
        ((kind, disks),) = value.items()
        if kind in VDEV_LATER:
            self.problem(
                self.join(where, kind),
                E_PROFILE_VALUE,
                f"{kind} vdevs are not set by OMVE (add it later with zpool add)",
            )
            return None
        if kind not in VDEV_MIN:
            self.problem(
                self.join(where, str(kind)),
                E_PROFILE_UNKNOWN,
                f"unknown vdev type (known: {', '.join(VDEV_MIN)})",
            )
            return None
        items = self._list(disks, ListOf(Str(DISK), min_items=VDEV_MIN[kind]), self.join(where, kind))
        return None if items is None else {"type": kind, "disks": items}

    def _hdd(self, value: Any, key: Key, where: str) -> Any:
        """The hard-disk tier: its keys depend on `type`."""
        if not isinstance(value, dict):
            self._wrong(where, "a mapping", value)
            return None
        kind = value.get("type")
        if kind not in ("array", "zfs"):
            self.problem(
                self.join(where, "type"),
                E_PROFILE_VALUE if kind else E_PROFILE_MISSING,
                "must be array or zfs",
            )
            return None
        return self.walk(value, HDD_ARRAY if kind == "array" else HDD_ZFS, where)

    @staticmethod
    def join(where: str, name: str) -> str:
        """Dotted key path."""
        return f"{where}.{name}" if where else name


def reserved_top(path: str) -> bool:
    """True when a folder's first part is a fixed place name."""
    return path.split("/", 1)[0] in RESERVED_TOP
