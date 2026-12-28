"""Docker: engine facts, config validation, compose projects (argv only, never a shell)."""

import json
import re

from omve.system import proc

PROJECT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def _project(p: str) -> str:
    """A compose project name, checked."""
    if not PROJECT.match(p):
        raise ValueError(f"not a project name: {p!r}")
    return p


def installed() -> bool:
    """True when the docker engine (dockerd) is installed."""
    import shutil

    return shutil.which("dockerd") is not None


def info(fmt: str) -> str:
    """docker info --format FMT ("" when the daemon does not answer)."""
    r = proc.run(["docker", "info", "--format", fmt], check=False, quiet=True)
    return r.out.strip() if r.rc == 0 else ""


def validate_config(path: str) -> str | None:
    """dockerd --validate --config-file PATH: None when valid, else the error text."""
    r = proc.run(["dockerd", "--validate", "--config-file", path], check=False, quiet=True)
    return None if r.rc == 0 else (r.err or r.out).strip()


def key_fingerprints(path: str) -> list[str]:
    """Fingerprints of the OpenPGP keys in a file (gpg --show-keys, nothing imported)."""
    out = proc.run(["gpg", "--show-keys", "--with-colons", path], check=False, quiet=True).out
    return [ln.split(":")[9] for ln in out.splitlines() if ln.startswith("fpr:")]


def key_fingerprints_of(data: bytes) -> list[str]:
    """Fingerprints of the OpenPGP keys in downloaded bytes (written to a private temp file)."""
    import tempfile

    with tempfile.NamedTemporaryFile(prefix="omve-key-", suffix=".asc") as f:
        f.write(data)
        f.flush()
        return key_fingerprints(f.name)


def group_members() -> list[str]:
    """Members of the docker group."""
    import grp

    try:
        return list(grp.getgrnam("docker").gr_mem)
    except KeyError:
        return []


def compose(project: str, app_dir: str, *args: str, timeout: float = 7200) -> str:
    """docker compose -p P -f compose.yaml --env-file .env ARGS (cwd = the app folder). The time covers
    downloading the images on a slow line."""
    argv = ["docker", "compose", "-p", _project(project), "-f", "compose.yaml", "--env-file", ".env", *args]
    return proc.run(argv, cwd=app_dir, timeout=timeout).out


def compose_config(project: str, app_dir: str) -> dict:
    """The resolved compose model (docker compose config --format json)."""
    return json.loads(compose(project, app_dir, "config", "--format", "json"))


def project_containers(project: str) -> list[dict]:
    """Containers of a project: {name, service, state, health}."""
    r = proc.run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            f"label=com.docker.compose.project={_project(project)}",
            "--format",
            "{{json .}}",
        ],
        check=False,
        quiet=True,
    )
    out = []
    for line in r.out.splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        status = c.get("Status", "")
        health = (
            "healthy"
            if "(healthy)" in status
            else "unhealthy"
            if "(unhealthy)" in status
            else ("starting" if "health: starting" in status else "")
        )
        labels = dict(kv.split("=", 1) for kv in (c.get("Labels") or "").split(",") if "=" in kv)
        out.append(
            {
                "name": c.get("Names"),
                "service": labels.get("com.docker.compose.service", ""),
                "state": c.get("State"),
                "health": health,
                "image": c.get("Image"),
                "update": labels.get("omve.update", ""),
            }
        )
    return out


def projects() -> list[str]:
    """Compose projects with containers on this machine."""
    r = proc.run(
        ["docker", "ps", "-a", "--format", '{{.Label "com.docker.compose.project"}}'], check=False, quiet=True
    )
    return sorted({p for p in r.out.split() if p})


def compose_attached(project: str, app_dir: str | None, *args: str) -> int:
    """docker compose with the terminal attached; without app_dir only -p (e.g. down of a project
    that is no longer in the profile)."""
    files = ["-f", "compose.yaml", "--env-file", ".env"] if app_dir else []
    return proc.run_attached(["docker", "compose", "-p", _project(project), *files, *args], cwd=app_dir)


def update_project(project: str) -> int:
    """SpyTower's omve-update for one project (snapshot, pull, up, wait, roll back)."""
    return proc.run_attached(["/usr/sbin/omve-update", "--project", _project(project)])
