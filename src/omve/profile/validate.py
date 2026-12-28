"""Validate a read profile: schema per file, then the rules that cross keys and files.

Every problem is collected (never only the first); any problem raises ProfileError at the end.
"""

import re
from pathlib import Path
from typing import Any

from omve.errors import (
    E_PROFILE_DUP,
    E_PROFILE_RESERVED,
    E_PROFILE_VALUE,
    E_SECRET_MISSING,
    E_STORAGE_OVERLAP,
    Problem,
    ProfileError,
)
from omve.profile import load, model
from omve.profile.load import RawApp, RawProfile
from omve.profile.schema import APP, APP_YAML, SERVER, STORAGE, Walker, reserved_top
from omve.profile.secrets import FILE as SECRETS

MEDIA_GROUP = "omve-media"
MEDIA_GID = 2100
SYSTEM_NAMES = frozenset(
    [
        "root",
        "daemon",
        "bin",
        "sys",
        "sync",
        "games",
        "man",
        "lp",
        "mail",
        "news",
        "uucp",
        "proxy",
        "www-data",
        "backup",
        "list",
        "irc",
        "gnats",
        "nobody",
        "_apt",
        "messagebus",
        "sshd",
        "postfix",
        "ntp",
        "ntpsec",
        "statd",
        "avahi",
        "admin",
        "openmediavault-webgui",
        "openmediavault-notify",
        "docker",
        "libvirt-qemu",
        "libvirt",
        "kvm",
        "sudo",
        "users",
        "staff",
    ]
)
PLACEHOLDERS = ("fast", "hdd", "app", "uid", "gid", "media_gid", "tz")
MIN_PASSWORD = 10
MIN_PASSPHRASE = 20
APP_RESERVED = ("secrets", ".env")


class Checker:
    """Holds the problems and warnings of one validation run."""

    def __init__(self) -> None:
        """Empty lists."""
        self.problems: list[Problem] = []
        self.warnings: list[str] = []

    def add(self, file: str, key: str, code: str, text: str) -> None:
        """Record a problem."""
        self.problems.append(Problem(file, key, code, text))

    def walk(self, file: str, value: Any, schema: Any) -> Any:
        """Normalized dict of one file (None when the file could not be read)."""
        return None if value is None else Walker(file, self.problems).walk(value, schema, "")


def _nested(a: str, b: str) -> bool:
    """True when two paths are equal or one is inside the other."""
    pa, pb = Path(a), Path(b)
    return pa == pb or pa in pb.parents or pb in pa.parents


def _server(c: Checker, s: dict[str, Any], raw: RawProfile) -> None:
    """Rules of server.yaml that need more than one key, and its secrets."""
    admin, smb = s.get("admin") or {}, s.get("smb") or {}
    for who, acc in (("admin", admin), ("smb", smb)):
        name = acc.get("user")
        if name and (name in SYSTEM_NAMES or name.startswith("omve-")):
            c.add("server.yaml", f"{who}.user", E_PROFILE_RESERVED, f"{name!r} is a system or service name")
    if admin.get("user") and admin.get("user") == smb.get("user"):
        c.add("server.yaml", "smb.user", E_PROFILE_VALUE, "must differ from admin.user")
    if admin.get("uid") and admin.get("uid") == smb.get("uid"):
        c.add("server.yaml", "smb.uid", E_PROFILE_DUP, "same uid as admin.uid")
    mail = s.get("mail")
    if mail is not None and mail.get("user") is None:
        mail["user"] = mail.get("to")
    if mail is None:
        c.warnings.append("server.yaml: no mail: section: alerts and reports are not sent")
    sec = raw.secrets
    if mail is not None and "MAIL_PASSWORD" not in sec:
        c.add(SECRETS, "MAIL_PASSWORD", E_SECRET_MISSING, "missing or empty: needed by the mail: section")
    if (s.get("features") or {}).get("backup"):
        if "BACKUP_PASSPHRASE" not in sec:
            c.add(SECRETS, "BACKUP_PASSPHRASE", E_SECRET_MISSING, "missing or empty: needed by backup")
        elif len(sec["BACKUP_PASSPHRASE"]) < MIN_PASSPHRASE:
            c.add(
                SECRETS, "BACKUP_PASSPHRASE", E_PROFILE_VALUE, f"must be at least {MIN_PASSPHRASE} characters"
            )
    for key in ("ADMIN_PASSWORD", "SMB_PASSWORD"):
        if key in sec and len(sec[key]) < MIN_PASSWORD:
            c.add(SECRETS, key, E_PROFILE_VALUE, f"must be at least {MIN_PASSWORD} characters")


def _disks(st: dict[str, Any]) -> list[tuple[str, str]]:
    """(dotted key, disk) of every disk named in storage.yaml."""
    out: list[tuple[str, str]] = []
    for tier in ("fast", "hdd"):
        section = st.get(tier) or {}
        for i, vdev in enumerate(section.get("vdevs") or []):
            out += [(f"{tier}.vdevs[{i}]", d) for d in (vdev or {}).get("disks") or [] if d]
        for role in ("data", "parity"):
            out += [(f"{tier}.{role}", d) for d in section.get(role) or [] if d]
    return out


def _storage(c: Checker, st: dict[str, Any], features: dict[str, Any]) -> None:
    """Rules of storage.yaml: defaults that depend on other keys, overlaps, duplicates, places."""
    fast, hdd = st.get("fast") or {}, st.get("hdd")
    if fast.get("pool") and fast.get("mountpoint") is None:
        fast["mountpoint"] = f"/mnt/{fast['pool']}"
    if hdd is not None and hdd.get("name") and hdd.get("mountpoint") is None:
        hdd["mountpoint"] = f"/mnt/{hdd['name']}"
    mounts = (fast.get("mountpoint"), (hdd or {}).get("mountpoint"))
    if all(mounts) and _nested(*mounts):  # type: ignore[arg-type]
        c.add("storage.yaml", "hdd.mountpoint", E_STORAGE_OVERLAP, "overlaps fast.mountpoint")
    if hdd is not None and hdd.get("type") == "zfs" and hdd.get("name") == fast.get("pool"):
        c.add("storage.yaml", "hdd.name", E_PROFILE_DUP, "same pool name as fast.pool")
    seen: dict[str, str] = {}
    for where, disk in _disks(st):
        if disk in seen:
            c.add("storage.yaml", where, E_PROFILE_DUP, f"disk {disk} is also in {seen[disk]}")
        seen.setdefault(disk, where)
    _backups(c, st, features)
    _folders(c, st)


def _backups(c: Checker, st: dict[str, Any], features: dict[str, Any]) -> None:
    """backups: place defaults and rules."""
    hdd, b = st.get("hdd"), st.get("backups") or {}
    if b.get("on") is None:
        b["on"] = "hdd" if hdd is not None else "fast"
    if b["on"] == "hdd" and hdd is None:
        c.add("storage.yaml", "backups.on", E_PROFILE_VALUE, "hdd, but there is no hdd: tier")
    if b["on"] == "fast" and features.get("backup"):
        c.add(
            "storage.yaml",
            "backups.on",
            E_PROFILE_VALUE,
            "a copy of the fast pool on the fast pool is not a backup (needs an hdd tier)",
        )
    array = hdd is not None and hdd.get("type") == "array"
    if b.get("disk") is not None and not array:
        c.add("storage.yaml", "backups.disk", E_PROFILE_VALUE, "only for an hdd tier of type array")
    elif array and b["on"] == "hdd":
        data = [d for d in hdd.get("data") or [] if d]
        if b.get("disk") is None and data:
            b["disk"] = data[0]
        elif b.get("disk") is not None and b["disk"] not in data:
            c.add("storage.yaml", "backups.disk", E_PROFILE_VALUE, "must be one of hdd.data")


def _folders(c: Checker, st: dict[str, Any]) -> None:
    """folders: tier defaults, unique paths and shares, reserved names, ZFS-only options."""
    hdd = st.get("hdd")
    zfs_hdd = hdd is not None and hdd.get("type") == "zfs"
    paths: set[tuple[str, str]] = set()
    shares: set[str] = {"backups"}
    for i, f in enumerate(st.get("folders") or []):
        if not f:
            continue
        key = f"folders[{i}]"
        if f.get("on") is None:
            f["on"] = "hdd" if hdd is not None else "fast"
        if f["on"] == "hdd" and hdd is None:
            c.add("storage.yaml", f"{key}.on", E_PROFILE_VALUE, "hdd, but there is no hdd: tier")
        path = f.get("path")
        if path:
            if reserved_top(path):
                c.add(
                    "storage.yaml",
                    f"{key}.path",
                    E_PROFILE_RESERVED,
                    f"{path.split('/')[0]!r} is made by OMVE",
                )
            if (f["on"], path) in paths:
                c.add("storage.yaml", f"{key}.path", E_PROFILE_DUP, f"{path} is given twice on {f['on']}")
            paths.add((f["on"], path))
        on_zfs = f["on"] == "fast" or zfs_hdd
        for opt in ("snapshots", "zfs"):
            if f.get(opt) is not None and not on_zfs:
                c.add("storage.yaml", f"{key}.{opt}", E_PROFILE_VALUE, "only for folders on a ZFS tier")
        if f.get("backup") is not None and f["on"] != "fast":
            c.add("storage.yaml", f"{key}.backup", E_PROFILE_VALUE, "only the fast tier is backed up")
        if f.get("backup") is None:
            f["backup"] = f["on"] == "fast"
        share = f.get("share")
        if share and share.get("name"):
            if share["name"] in shares:
                code = E_PROFILE_RESERVED if share["name"] == "backups" else E_PROFILE_DUP
                c.add("storage.yaml", f"{key}.share.name", code, f"share {share['name']} already exists")
            shares.add(share["name"])
        subs = [s for s in f.get("subfolders") or [] if s]
        if len(subs) != len(set(subs)):
            c.add("storage.yaml", f"{key}.subfolders", E_PROFILE_DUP, "a subfolder is given twice")


def _app(c: Checker, raw_app: RawApp, app: dict[str, Any], ctx: dict[str, Any]) -> None:
    """Rules of one app: accounts, folders, env placeholders, secrets."""
    file = f"apps/{raw_app.name}/app.yaml"
    accounts = [a for a in [app.get("account"), *(app.get("accounts") or [])] if a]
    names = {a.get("name") for a in accounts}
    for i, acc in enumerate(accounts):
        where = "account" if i == 0 else f"accounts[{i - 1}]"
        name, uid = acc.get("name"), acc.get("uid")
        if name in ctx["people"] or name in SYSTEM_NAMES or name == MEDIA_GROUP:
            c.add(file, f"{where}.name", E_PROFILE_RESERVED, f"{name!r} is taken")
        elif name in ctx["names"]:
            c.add(file, f"{where}.name", E_PROFILE_DUP, f"{name} is also used by {ctx['names'][name]}")
        if uid == MEDIA_GID:
            c.add(file, f"{where}.uid", E_PROFILE_DUP, f"{MEDIA_GID} is the gid of {MEDIA_GROUP}")
        elif uid in ctx["uids"]:
            c.add(file, f"{where}.uid", E_PROFILE_DUP, f"uid {uid} is also used by {ctx['uids'][uid]}")
        ctx["names"].setdefault(name, raw_app.name)
        ctx["uids"].setdefault(uid, raw_app.name)
    paths: set[str] = set()
    for i, f in enumerate(app.get("folders") or []):
        if not f:
            continue
        where = f"folders[{i}]"
        if f.get("path") in paths:
            c.add(file, f"{where}.path", E_PROFILE_DUP, f"{f['path']} is given twice")
        paths.add(f.get("path"))
        if f.get("path") and f["path"].split("/")[0] in APP_RESERVED:
            c.add(file, f"{where}.path", E_PROFILE_RESERVED, "made by OMVE (secret files)")
        if f.get("owner") is None and app.get("account"):
            f["owner"] = app["account"].get("name")
        elif f.get("owner") not in names:
            c.add(file, f"{where}.owner", E_PROFILE_VALUE, "must be one of the app's accounts")
        for opt in ("snapshots", "zfs"):
            if f.get(opt) is not None and not f.get("dataset"):
                c.add(file, f"{where}.{opt}", E_PROFILE_VALUE, "only with dataset: true")
    if app.get("needs_hdd") and not ctx["hdd"]:
        c.add(file, "needs_hdd", E_PROFILE_VALUE, "the app needs an hdd tier and there is none")
    for key, value in (app.get("env") or {}).items():
        for ph in re.findall(r"\{([^{}]*)\}", str(value)):
            if ph not in PLACEHOLDERS:
                c.add(
                    file,
                    f"env.{key}",
                    E_PROFILE_VALUE,
                    f"unknown placeholder {{{ph}}} (known: {PLACEHOLDERS})",
                )
            elif ph == "hdd" and not ctx["hdd"]:
                c.add(file, f"env.{key}", E_PROFILE_VALUE, "{hdd} used but there is no hdd tier")
    env_keys = set(app.get("env") or {})
    prefix = raw_app.name.upper().replace("-", "_")
    for kind in ("secrets", "secret_files"):
        for name in app.get(kind) or []:
            if name in env_keys:
                c.add(file, f"{kind}.{name}", E_PROFILE_DUP, "also set in env:")
            key = f"{prefix}_{name}"
            if name and key not in ctx["secrets"]:
                c.add(SECRETS, key, E_SECRET_MISSING, f"missing or empty: needed by app {raw_app.name}")
            elif name and kind == "secrets" and "'" in ctx["secrets"][key]:
                c.add(SECRETS, key, E_PROFILE_VALUE, "may not contain ' (single quote)")
            ctx["used"].add(key)
    if app.get("privileged"):
        c.warnings.append(f"{file}: privileged: true gives the container full access to the server")


def _apps(c: Checker, raw: RawProfile, server: dict[str, Any] | None, storage: dict[str, Any] | None) -> list:
    """Validate every app; returns (raw app, normalized app.yaml) pairs."""
    people = {(server.get(k) or {}).get("user") for k in ("admin", "smb")} if server else set()
    ctx = {
        "people": people,
        "names": {},
        "uids": {},
        "secrets": raw.secrets,
        "used": set(),
        "hdd": bool(storage and storage.get("hdd")),
    }
    out = []
    for raw_app in raw.apps:
        if not APP.match(raw_app.name):
            c.add(
                f"apps/{raw_app.name}",
                "",
                E_PROFILE_VALUE,
                "app folder name: a-z, 0-9 and -, starting with a letter",
            )
        app = c.walk(f"apps/{raw_app.name}/app.yaml", raw_app.app, APP_YAML)
        if app is not None:
            _app(c, raw_app, app, ctx)
        out.append((raw_app, app))
    if raw.apps and server and not (server.get("features") or {}).get("docker"):
        c.warnings.append("features.docker is false: the apps/ folder is ignored")
    known = {"ADMIN_PASSWORD", "SMB_PASSWORD", "MAIL_PASSWORD", "BACKUP_PASSPHRASE"} | ctx["used"]
    for key in sorted(set(raw.secrets) - known):
        c.warnings.append(f"{SECRETS}: {key} is not used by the profile")
    return out


def validate(raw: RawProfile, problems: list[Problem] | None = None) -> model.Profile:
    """Validate a read profile; ProfileError lists every problem (including the read ones)."""
    c = Checker()
    c.problems += problems or []
    server = c.walk("server.yaml", raw.server, SERVER)
    storage = c.walk("storage.yaml", raw.storage, STORAGE)
    if server is not None:
        _server(c, server, raw)
    if storage is not None:
        _storage(c, storage, (server or {}).get("features") or {})
    apps = _apps(c, raw, server, storage)
    if c.problems:
        raise ProfileError(c.problems)
    assert server is not None and storage is not None
    built = tuple(
        model.build(model.App, {**app, "name": ra.name, "compose": ra.compose or {}}) for ra, app in apps
    )
    return model.Profile(
        root=str(raw.root),
        server=model.build(model.Server, server),
        storage=model.build(model.Storage, storage),
        apps=built,
        keys=tuple(raw.keys),
        secrets=raw.secrets,
        warnings=tuple(c.warnings),
    )


def load_profile(root: Path | str) -> model.Profile:
    """Read and validate a profile folder (permission problems stop before anything is read)."""
    raw, problems = load.read(Path(root))
    if problems and raw.server is None and raw.storage is None and not raw.apps:
        raise ProfileError(problems)
    return validate(raw, problems)
