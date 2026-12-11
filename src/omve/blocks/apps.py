"""Block apps: one group of steps per profile app, alphabetical: files (.env, secret files),
folders, validation + security lint, start with --wait (specs/rebuild/blocks/5-docker-apps.md)."""

import hashlib
import os
import re
from collections.abc import Iterator
from typing import Any

from omve.blocks.base import warn_once
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import (
    E_APP_CAP,
    E_APP_DEVICE,
    E_APP_HOST,
    E_APP_PRIV,
    E_APP_SOCK,
    E_APP_UNCONFINED,
    E_PROFILE_VALUE,
    E_VERIFY,
    OmveError,
)

MEDIA_GID = 2100
BAD_CAPS = {"SYS_ADMIN", "SYS_MODULE", "SYS_PTRACE", "SYS_RAWIO", "DAC_READ_SEARCH", "BPF", "SYS_BOOT", "ALL"}
UNCONFINED = {
    "apparmor:unconfined",
    "apparmor=unconfined",
    "seccomp:unconfined",
    "seccomp=unconfined",
    "no-new-privileges:false",
    "no-new-privileges=false",
}
DB_IMAGES = {"postgres", "mariadb", "mysql", "redis"}
SOCKS = {"/var/run/docker.sock", "/run/docker.sock", "/run/containerd/containerd.sock"}
# Binding one of these whole folders hands over the Docker socket or the host system.
HOST_DIRS = {
    "/",
    "/run",
    "/var/run",
    "/var",
    "/run/containerd",
    "/var/lib/docker",
    "/var/lib/containerd",
    "/etc",
    "/root",
    "/boot",
    "/dev",
    "/proc",
    "/sys",
    "/usr",
    "/home",
}
SECRETS_DIR = "secrets"
STANDARD = ("TZ", "PUID", "PGID", "PGID_MEDIA", "FAST", "HDD", "APP_DIR")


# --- the files ---------------------------------------------------------------------------------
def app_dir(ctx: Ctx, app) -> str:
    """<F mp>/apps/<app>."""
    return f"{ctx.profile.storage.fast.mountpoint}/apps/{app.name}"


def secrets_dir(ctx: Ctx, app) -> str:
    """<app dir>/secrets."""
    return f"{app_dir(ctx, app)}/{SECRETS_DIR}"


def hdd_mp(ctx: Ctx) -> str:
    """The hdd tier's mountpoint, "" without one."""
    h = ctx.profile.storage.hdd
    return h.mountpoint if h else ""


def timezone(ctx: Ctx) -> str:
    """The server's time zone (/etc/timezone)."""
    return (ctx.sys.files.read_text("/etc/timezone") or "Etc/UTC").strip() or "Etc/UTC"


def account_var(app, acc) -> str:
    """PUID_<X> of an extra account: omve-nextcloud-db -> PUID_DB, omve-pihole -> PUID_PIHOLE."""
    short = acc.name.removeprefix("omve-").removeprefix(f"{app.name}-")
    return "PUID_" + short.upper().replace("-", "_")


def quote(key: str, value: str) -> str:
    """One .env line; single quotes keep the value literal (no ${} in it)."""
    if re.fullmatch(r"[A-Za-z0-9_./:,@+-]*", value):
        return f"{key}={value}"
    if "'" not in value and "\n" not in value:
        return f"{key}='{value}'"
    raise OmveError(E_PROFILE_VALUE, f"{key}: a value with ' or a line break cannot go into .env")


def env_values(ctx: Ctx, app) -> list[tuple[str, str]]:
    """Every .env entry in order: standard ones, extra accounts, app env, secrets."""
    fm = ctx.profile.storage.fast.mountpoint
    tz = timezone(ctx)
    std = [
        ("TZ", tz),
        ("PUID", str(app.account.uid)),
        ("PGID", str(app.account.uid)),
        ("PGID_MEDIA", str(MEDIA_GID)),
        ("FAST", fm),
        ("HDD", hdd_mp(ctx)),
        ("APP_DIR", app_dir(ctx, app)),
    ]
    std += [(account_var(app, a), str(a.uid)) for a in app.accounts]
    holders = {
        "fast": fm,
        "hdd": hdd_mp(ctx),
        "app": app.name,
        "uid": str(app.account.uid),
        "gid": str(app.account.uid),
        "media_gid": str(MEDIA_GID),
        "tz": tz,
    }
    taken = {k for k, _ in std}
    out = list(std)
    for k, v in app.env:
        if k in taken:
            raise OmveError(E_PROFILE_VALUE, f"apps/{app.name}: env {k} is set by OMVE")
        out.append((k, str(v).format(**holders) if isinstance(v, str) else str(v)))
    for name in app.secrets:
        out.append((name, ctx.profile.secrets[app.secret_key(name)]))
    return out


def env_text(ctx: Ctx, app) -> str:
    """The .env file."""
    return "# Written by OMVE from the profile: change the profile, not this file.\n" + "".join(
        quote(k, v) + "\n" for k, v in env_values(ctx, app)
    )


def profile_files(ctx: Ctx, app) -> dict[str, bytes]:
    """compose.yaml and every other file of the app's profile folder except app.yaml."""
    src = f"{ctx.profile.root}/apps/{app.name}"
    f = ctx.sys.files
    out = {}
    for rel in f.list_files(src):
        if rel == "app.yaml" or rel.split("/")[0] in (SECRETS_DIR, ".env"):
            continue
        out[rel] = f.read_bytes(f"{src}/{rel}") or b""
    return out


def secret_values(ctx: Ctx, app) -> dict[str, str]:
    """secrets/<name lower> -> value."""
    return {n.lower(): ctx.profile.secrets[app.secret_key(n)] for n in app.secret_files}


def wanted_files(ctx: Ctx, app) -> list[tuple[str, bytes, int]]:
    """(path, content, mode) of every root-owned file in the app folder."""
    d = app_dir(ctx, app)
    out = [(f"{d}/{rel}", data, 0o644) for rel, data in profile_files(ctx, app).items()]
    out.append((f"{d}/.env", env_text(ctx, app).encode(), 0o600))
    # Secret files: 0444 inside a 0700 root folder: unreachable on the host for anyone but root,
    # readable inside the containers that mount them (whatever account they run as).
    out += [(f"{d}/{SECRETS_DIR}/{n}", v.encode(), 0o444) for n, v in secret_values(ctx, app).items()]
    return out


def files_step(app) -> Step:
    """Compose file, other files, .env and secret files as wanted (never logged)."""

    def wrong(ctx: Ctx) -> list[tuple[str, bytes, int]]:
        """Files that differ."""
        f = ctx.sys.files
        return [
            (p, data, m)
            for p, data, m in wanted_files(ctx, app)
            if f.read_bytes(p) != data or f.owner_mode(p) != ("root", "root", m)
        ]

    def check(ctx: Ctx) -> Change | None:
        """All equal, secrets folder 0700 root."""
        bad = wrong(ctx)
        sd_ok = not app.secret_files or ctx.sys.files.owner_mode(secrets_dir(ctx, app)) == (
            "root",
            "root",
            0o700,
        )
        if not bad and sd_ok:
            return None
        if not bad:
            return Change(f"{app.name}: secrets folder 0700 root")
        return Change(f"{app.name}: files " + ", ".join(p.rsplit("/", 1)[1] for p, _, _ in bad))

    def apply(ctx: Ctx) -> None:
        """write_if_changed each."""
        f = ctx.sys.files
        if app.secret_files:
            f.ensure_dir(secrets_dir(ctx, app), 0o700)
            f.set_owner_mode(secrets_dir(ctx, app), "root", "root", 0o700)
        for p, data, m in wrong(ctx):
            parent = p.rsplit("/", 1)[0]
            if parent not in (app_dir(ctx, app), secrets_dir(ctx, app)):
                f.ensure_dir(parent)
            f.write_if_changed(p, data, mode=m)

    return Step(f"apps.files:{app.name}", f"{app.name} files", check, apply, idle=False)


def folders_step(app) -> Step:
    """app.yaml folders exist with owner/mode (Docker would create missing binds as root)."""

    def wanted(ctx: Ctx) -> list[tuple[str, str, int]]:
        """(path, owner, mode) in order (parents first)."""
        d = app_dir(ctx, app)
        return [(f"{d}/{x.path}", x.owner, int(x.mode, 8)) for x in sorted(app.folders, key=lambda x: x.path)]

    def wrong(ctx: Ctx) -> list[tuple[str, str, int]]:
        """Folders missing or with another owner (group and mode are set when made: images such as
        linuxserver and Pi-hole change them at every start)."""
        f = ctx.sys.files
        return [(p, o, m) for p, o, m in wanted(ctx) if (f.owner_mode(p) or ("",))[0] != o]

    def check(ctx: Ctx) -> Change | None:
        """All right."""
        bad = wrong(ctx)
        return (
            Change(f"{app.name}: folders " + ", ".join(p.rsplit("/apps/", 1)[1] for p, _, _ in bad))
            if bad
            else None
        )

    def apply(ctx: Ctx) -> None:
        """mkdir + chown/chmod."""
        f = ctx.sys.files
        for p, o, m in wrong(ctx):
            f.ensure_dir(p, m, o, o)
            f.set_owner_mode(p, o, o, m)

    return Step(f"apps.folders:{app.name}", f"{app.name} folders", check, apply, idle=False)


# --- security lint -----------------------------------------------------------------------------
def _vol_source(v: Any) -> str:
    """Source of a volume entry (long or short syntax)."""
    if isinstance(v, dict):
        return str(v.get("source", ""))
    return str(v).split(":", 1)[0]


def _dev_source(d: Any) -> str:
    """Host side of a device entry."""
    if isinstance(d, dict):
        return str(d.get("source", d.get("path_on_host", "")))
    return str(d).split(":", 1)[0]


def _limit(svc: dict, key: str) -> bool:
    """A memory/pids limit is set (deploy.resources.limits or the old keys)."""
    lim = ((svc.get("deploy") or {}).get("resources") or {}).get("limits") or {}
    old = {"memory": ("mem_limit",), "pids": ("pids_limit",)}[key]
    return bool(lim.get(key)) or any(svc.get(k) for k in old)


def _bind_problem(where: str, source: str) -> tuple[str, str] | None:
    """A host path that must never be bound into a container."""
    src = os.path.normpath(source) if source.startswith("/") else source
    if src in SOCKS:
        return E_APP_SOCK, f"{where}: mounts the Docker socket (= root on the server)"
    if src in HOST_DIRS:
        return E_APP_HOST, f"{where}: mounts the host folder {src} (holds the Docker socket or the system)"
    return None


def lint(app, model: dict) -> tuple[list[tuple[str, str]], list[str]]:
    """Security lint of a compose model: (refused [(code, text)], warnings)."""
    errs: list[tuple[str, str]] = []
    warns: list[str] = []
    allowed_devs = set(app.devices)
    for vname, vol in sorted((model.get("volumes") or {}).items()):
        dev = str(((vol or {}).get("driver_opts") or {}).get("device", ""))
        bad_vol = _bind_problem(f"{app.name}/volume {vname}", dev) if dev else None
        if bad_vol:
            errs.append(bad_vol)
    for name, svc in sorted((model.get("services") or {}).items()):
        where = f"{app.name}/{name}"
        for v in svc.get("volumes") or []:
            bad_bind = _bind_problem(where, _vol_source(v))
            if bad_bind:
                errs.append(bad_bind)
        if svc.get("privileged") and not app.privileged:
            errs.append((E_APP_PRIV, f"{where}: privileged without `privileged: true` in app.yaml"))
        for k in ("network_mode", "pid", "ipc", "userns_mode", "uts", "cgroup"):
            if str(svc.get(k, "")) == "host":
                errs.append((E_APP_HOST, f"{where}: {k}: host"))
        for d in svc.get("devices") or []:
            if _dev_source(d) not in allowed_devs:
                errs.append(
                    (E_APP_DEVICE, f"{where}: device {_dev_source(d)} not listed in app.yaml devices")
                )
        if svc.get("device_cgroup_rules"):
            errs.append((E_APP_DEVICE, f"{where}: device_cgroup_rules (access to host devices)"))
        bad = sorted({str(c).upper().removeprefix("CAP_") for c in svc.get("cap_add") or []} & BAD_CAPS)
        if bad:
            errs.append((E_APP_CAP, f"{where}: cap_add {', '.join(bad)}"))
        for o in svc.get("security_opt") or []:
            if str(o).replace(" ", "").lower() in UNCONFINED:
                errs.append((E_APP_UNCONFINED, f"{where}: security_opt {o}"))
        if "ALL" not in {str(c).upper() for c in svc.get("cap_drop") or []}:
            warns.append(f"{where}: no cap_drop: [ALL]")
        if not svc.get("healthcheck") or (svc.get("healthcheck") or {}).get("disable"):
            warns.append(f"{where}: no healthcheck")
        if not (_limit(svc, "memory") and _limit(svc, "pids")):
            warns.append(f"{where}: no memory or pids limit")
        if not svc.get("restart"):
            warns.append(f"{where}: no restart policy")
        image = str(svc.get("image", ""))
        repo, _, tag = image.rpartition(":") if ":" in image.rsplit("/", 1)[-1] else (image, "", "latest")
        if repo.rsplit("/", 1)[-1] in DB_IMAGES and tag == "latest":
            warns.append(f"{where}: database image {image} on 'latest' (pin the major version)")
    return errs, warns


def lint_raise(ctx: Ctx, app, model: dict) -> None:
    """Warn once per warning; the first refused rule is a Fatal error naming all of them."""
    errs, warns = lint(app, model)
    for w in warns:
        warn_once(ctx, w)
    if errs:
        raise OmveError(errs[0][0], "; ".join(t for _, t in errs), "see apps/README.md for the rules")


VAR_RE = re.compile(r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)([:]?[-?+][^}]*)?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


def _strings(node: Any) -> Iterator[str]:
    """Every string (keys too) inside a parsed YAML tree."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def unset_vars(compose: dict, defined: set[str]) -> list[str]:
    """Variables compose.yaml uses without a default that .env never sets (compose would put "" there
    silently: e.g. a container running as the wrong user)."""
    out = set()
    for s in _strings(compose):
        for m in VAR_RE.finditer(s):
            name, mod = m.group(1) or m.group(3), m.group(2) or ""
            if name and name not in defined and not mod.lstrip(":").startswith(("-", "+")):
                out.add(name)
    return sorted(out)


def validate_step(app) -> Step:
    """docker compose config works and the lint passes (check only)."""

    def check(ctx: Ctx) -> Change | None:
        """Every variable is set; resolved config when the files are there, else the profile's YAML."""
        missing = unset_vars(dict(app.compose), {k for k, _ in env_values(ctx, app)})
        if missing:
            raise OmveError(
                E_PROFILE_VALUE,
                f"apps/{app.name}/compose.yaml uses {', '.join('${' + n + '}' for n in missing)}, "
                "which .env never sets",
                "set it in app.yaml env/secrets, give it a default (${NAME:-value}) or use a name "
                "OMVE writes (apps/README.md: PUID, PGID, PUID_<ACCOUNT>, TZ, FAST, HDD, APP_DIR...)",
            )
        if not ctx.sys.docker.installed() or ctx.sys.files.read_text(f"{app_dir(ctx, app)}/.env") is None:
            lint_raise(ctx, app, dict(app.compose))
            return None
        lint_raise(ctx, app, ctx.sys.docker.compose_config(app.name, app_dir(ctx, app)))
        return None

    def apply(ctx: Ctx) -> None:
        """Never runs."""
        raise AssertionError("check-only step")

    return Step(
        f"apps.validate:{app.name}", f"{app.name} passes the security rules", check, apply, idle=False
    )


# --- start -------------------------------------------------------------------------------------
def app_hash(ctx: Ctx, app) -> str:
    """sha256 over every file OMVE writes for the app."""
    h = hashlib.sha256()
    for p, data, _ in sorted(wanted_files(ctx, app)):
        h.update(p.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def not_running(ctx: Ctx, app) -> list[str]:
    """Services without a running (and healthy, when checked) container."""
    cs = {c["service"]: c for c in ctx.sys.docker.project_containers(app.name)}
    bad = []
    for s in sorted(app.compose.get("services") or {}):
        c = cs.get(s)
        if c is None or c["state"] != "running" or c["health"] in ("unhealthy", "starting"):
            bad.append(s)
    return bad


def up_step(app) -> Step:
    """Started with the current files; every service running/healthy."""
    key = f"app_hash:{app.name}"

    def check(ctx: Ctx) -> Change | None:
        """Hash recorded and every service up."""
        if not ctx.sys.docker.installed():
            return Change(f"start {app.name} (after Docker)")
        changed = ctx.state.get(key) != app_hash(ctx, app)
        down = not_running(ctx, app)
        if not changed and not down:
            return None
        why = "new settings" if changed else "not running: " + ", ".join(down)
        return Change(f"start {app.name} ({why})")

    def apply(ctx: Ctx) -> None:
        """docker compose up -d --wait; record the hash."""
        ctx.sys.docker.compose(
            app.name, app_dir(ctx, app), "up", "-d", "--remove-orphans", "--wait", "--wait-timeout", "600"
        )
        down = not_running(ctx, app)
        if down:
            raise OmveError(
                E_VERIFY,
                f"{app.name}: not running after start: {', '.join(down)}",
                f"docker compose -p {app.name} logs",
            )
        ctx.state.put(key, app_hash(ctx, app))

    return Step(f"apps.up:{app.name}", f"{app.name} running", check, apply, idle=False)


def leftovers_step() -> Step:
    """Apps deployed but no longer in the profile: told, never removed."""

    def check(ctx: Ctx) -> Change | None:
        """Warn per leftover project."""
        if ctx.sys.docker.installed():
            names = {a.name for a in ctx.profile.apps}
            for p in ctx.sys.docker.projects():
                if p not in names:
                    warn_once(ctx, f"app {p} is still deployed: `omve apps down {p}`")
        return None

    return Step("apps.leftovers", "no apps left behind", check, lambda c: None, idle=False)


def steps(ctx: Ctx) -> Iterator[Step]:
    """Per app (alphabetical): files, folders, validate, up; then leftovers."""
    for app in sorted(ctx.profile.apps, key=lambda a: a.name):
        yield files_step(app)
        yield folders_step(app)
        yield validate_step(app)
        yield up_step(app)
    yield leftovers_step()


def enabled(ctx: Ctx) -> bool:
    """On with features.docker."""
    return ctx.profile.server.features.docker


BLOCK = Block("apps", "Apps", steps, enabled)
