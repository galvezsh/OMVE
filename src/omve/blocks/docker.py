"""Block docker: Docker's own repository (key fingerprint checked), daemon.json before the
packages, systemd drop-in, data in /var/lib/docker, security checks (blocks/5-docker-apps.md)."""

import json
from collections.abc import Iterator

from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import E_DOCKER_GROUP, E_DOCKER_KEY, E_DOCKER_SECURITY, E_VERIFY, OmveError

KEY_URL = "https://download.docker.com/linux/debian/gpg"
KEY_FILE = "/etc/apt/keyrings/docker.asc"
KEY_FPR = "9DC858229FC7DD38854AE2D88D81803C0EBFCD88"
SOURCES = "/etc/apt/sources.list.d/docker.sources"
DAEMON_JSON = "/etc/docker/daemon.json"
DROPIN = "/etc/systemd/system/docker.service.d/10-omve.conf"
PACKAGES = ("docker-ce", "docker-ce-cli", "containerd.io", "docker-buildx-plugin", "docker-compose-plugin")
RESTART_FLAG = "docker_restart_needed"
DATA_ROOT = "/var/lib/docker"  # always on the system disk (0.20)


def daemon_config(ctx: Ctx) -> dict:
    """daemon.json wanted."""
    return {
        "data-root": DATA_ROOT,
        "storage-driver": "overlay2",
        "no-new-privileges": True,
        "live-restore": False,
        "shutdown-timeout": 30,
        "log-driver": "local",
        "log-opts": {"max-size": "10m", "max-file": "3"},
        "icc": False,
        "userland-proxy": False,
        "default-address-pools": [{"base": "172.20.0.0/14", "size": 24}],
    }


def daemon_text(ctx: Ctx) -> str:
    """daemon.json as written."""
    return json.dumps(daemon_config(ctx), indent=2, sort_keys=True) + "\n"


def sources_text(ctx: Ctx) -> str:
    """Docker's apt source (deb822)."""
    codename = ctx.sys.host.os_release().get("VERSION_CODENAME", "trixie")
    return (
        "Types: deb\nURIs: https://download.docker.com/linux/debian\n"
        f"Suites: {codename}\nComponents: stable\nArchitectures: {ctx.sys.host.dpkg_arch()}\n"
        f"Signed-By: {KEY_FILE}\n"
    )


def dropin_text(ctx: Ctx) -> str:
    """docker.service waits for ZFS and the apps folder (not the hdd: only its apps must fail)."""
    fm = ctx.profile.storage.fast.mountpoint
    return (
        "# Managed by OMVE.\n[Unit]\nAfter=zfs-import.target zfs-mount.service\nWants=zfs-mount.service\n"
        f"RequiresMountsFor={fm}/apps\n"
    )


def _mark_restart(ctx: Ctx) -> None:
    """A running Docker must restart to read the new config."""
    if ctx.sys.systemd.is_active("docker.service"):
        ctx.state.put(RESTART_FLAG, True)


# --- steps ------------------------------------------------------------------------------------
def _key_check(ctx: Ctx) -> Change | None:
    """The key file is Docker's (fingerprint) and world-readable."""
    f = ctx.sys.files
    om = f.owner_mode(KEY_FILE)
    if om is not None and om[2] == 0o644 and KEY_FPR in ctx.sys.docker.key_fingerprints(KEY_FILE):
        return None
    return Change("Docker's repository key (fingerprint checked)")


def _key_apply(ctx: Ctx) -> None:
    """Download, check the fingerprint, install 0644."""
    data = ctx.sys.host.fetch(KEY_URL)
    fprs = ctx.sys.docker.key_fingerprints_of(data)
    if KEY_FPR not in fprs:
        raise OmveError(
            E_DOCKER_KEY,
            f"Docker's key has fingerprint(s) {fprs}, expected {KEY_FPR}",
            "check https://docs.docker.com/engine/install/debian/ before going on",
        )
    ctx.sys.files.ensure_dir("/etc/apt/keyrings")
    ctx.sys.files.write_if_changed(KEY_FILE, data.decode(), mode=0o644)


def _file_check(path: str, text_fn, what: str):
    """check() for a file with exact content."""

    def check(ctx: Ctx) -> Change | None:
        """Content equal."""
        return None if ctx.sys.files.read_text(path) == text_fn(ctx) else Change(what)

    return check


def _repo_apply(ctx: Ctx) -> None:
    """Write the source, refresh apt."""
    ctx.sys.files.write_if_changed(SOURCES, sources_text(ctx))
    ctx.sys.apt.update()


def _daemon_check(ctx: Ctx) -> Change | None:
    """daemon.json (parsed) equals the wanted config."""
    text = ctx.sys.files.read_text(DAEMON_JSON)
    try:
        current = json.loads(text) if text else None
    except ValueError:
        current = None
    return None if current == daemon_config(ctx) else Change(f"Docker settings (data in {DATA_ROOT})")


def _daemon_apply(ctx: Ctx) -> None:
    """Write; validate with dockerd when it exists (restore the old file when invalid)."""
    f = ctx.sys.files
    old = f.read_text(DAEMON_JSON)
    f.ensure_dir("/etc/docker")
    f.write_if_changed(DAEMON_JSON, daemon_text(ctx))
    if ctx.sys.docker.installed():
        err = ctx.sys.docker.validate_config(DAEMON_JSON)
        if err is not None:
            if old is not None:
                f.write_if_changed(DAEMON_JSON, old)
            raise OmveError(E_VERIFY, f"dockerd refuses the new daemon.json: {err}")
    _mark_restart(ctx)


def _dropin_apply(ctx: Ctx) -> None:
    """Write the drop-in, reload systemd."""
    ctx.sys.files.ensure_dir("/etc/systemd/system/docker.service.d")
    ctx.sys.files.write_if_changed(DROPIN, dropin_text(ctx))
    ctx.sys.systemd.daemon_reload()
    _mark_restart(ctx)


def _packages_check(ctx: Ctx) -> Change | None:
    """Docker's packages."""
    missing = [p for p in PACKAGES if not ctx.sys.apt.installed(p)]
    return Change("install " + " ".join(missing)) if missing else None


def _running_check(ctx: Ctx) -> Change | None:
    """Docker and containerd on, with the wanted root folder and driver."""
    s, d = ctx.sys.systemd, ctx.sys.docker
    if not d.installed():
        return Change("start Docker (after the packages)")
    ok = all(s.is_active(u) and s.is_enabled(u) for u in ("docker.service", "containerd.service"))
    if ok and d.info("{{.DockerRootDir}}") == DATA_ROOT and d.info("{{.Driver}}") == "overlay2":
        return None
    return Change(f"Docker running with its data in {DATA_ROOT}")


def _running_apply(ctx: Ctx) -> None:
    """Validate, stop, start (reads the new config)."""
    s, d = ctx.sys.systemd, ctx.sys.docker
    err = d.validate_config(DAEMON_JSON)
    if err is not None:
        raise OmveError(E_VERIFY, f"dockerd refuses daemon.json: {err}")
    s.stop("docker.socket", check=False)
    s.stop("docker.service", check=False)
    for u in ("containerd.service", "docker.socket", "docker.service"):
        s.enable_now(u)
    ctx.state.put(RESTART_FLAG, False)


def _security_check(ctx: Ctx) -> Change | None:
    """AppArmor, seccomp and no-new-privileges on; no TCP socket (check only)."""
    opts = ctx.sys.docker.info("{{json .SecurityOptions}}")
    missing = [n for n in ("name=apparmor", "name=seccomp", "name=no-new-privileges") if n not in opts]
    text = ctx.sys.files.read_text(DAEMON_JSON) or "{}"
    if "hosts" in json.loads(text):
        missing.append("no TCP socket (remove 'hosts' from daemon.json)")
    if missing:
        raise OmveError(
            E_DOCKER_SECURITY,
            "Docker security options missing: " + ", ".join(missing),
            "AppArmor off? check apparmor.service and the kernel command line",
        )
    return None


def _group_check(ctx: Ctx) -> Change | None:
    """Nobody in the docker group (it equals root without a password; check only)."""
    members = ctx.sys.docker.group_members()
    if members:
        raise OmveError(
            E_DOCKER_GROUP,
            f"in the docker group: {', '.join(members)} (as good as root)",
            "gpasswd -d <user> docker for each, then run again",
        )
    return None


def _restart_check(ctx: Ctx) -> Change | None:
    """A config change made while Docker ran needs a restart."""
    return Change("restart Docker to use the new settings") if ctx.state.get(RESTART_FLAG) else None


def _restart_apply(ctx: Ctx) -> None:
    """Ask when containers run (--yes = yes), restart."""
    running = ctx.sys.docker.info("{{.ContainersRunning}}")
    if running not in ("", "0") and not ctx.ui.ask(
        f"Restart Docker now ({running} containers stop and start)?"
    ):
        ctx.ui.warn("Docker not restarted: the new settings apply at the next restart")
    else:
        ctx.sys.systemd.restart("docker.service")
    ctx.state.put(RESTART_FLAG, False)


def _never(ctx: Ctx) -> None:
    """Check-only steps never apply."""
    raise AssertionError("check-only step")


def steps(ctx: Ctx) -> Iterator[Step]:
    """Config first, then packages, then the running engine and its checks."""
    yield Step("docker.key", "Docker repository key", _key_check, _key_apply)
    yield Step(
        "docker.repo",
        "Docker repository",
        _file_check(SOURCES, sources_text, "Docker's apt repository"),
        _repo_apply,
    )
    yield Step("docker.daemon-json", "Docker settings", _daemon_check, _daemon_apply, idle=False)
    yield Step(
        "docker.dropin",
        "Docker waits for ZFS",
        _file_check(DROPIN, dropin_text, "docker.service waits for ZFS and the apps folder"),
        _dropin_apply,
        idle=False,
    )
    yield Step(
        "docker.packages",
        "Docker packages",
        _packages_check,
        lambda c: c.sys.apt.install(*[p for p in PACKAGES if not c.sys.apt.installed(p)]),
    )
    yield Step("docker.running", "Docker running", _running_check, _running_apply, idle=False)
    yield Step("docker.security", "Docker security options", _security_check, _never, idle=False)
    yield Step("docker.group", "docker group empty", _group_check, _never, idle=False)
    yield Step(
        "docker.restart-needed", "Docker uses its settings", _restart_check, _restart_apply, idle=False
    )


BLOCK = Block("docker", "Docker", steps, enabled=lambda c: c.profile.server.features.docker)
