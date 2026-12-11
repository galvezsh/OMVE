"""What the nightly job does to the machine: database dumps, ZFS snapshots, the private mount tree
for Borg, SnapRAID, mail. Port of 0.18 sbin/omve-nightly (argv lists, no shell on the host)."""

import json
import os
import sqlite3
import subprocess
import time

from omve.system import disks, proc

SNAP = "omve-nightly"
TREE = "/run/omve-nightly"
LANG_DIR = "/usr/share/openmediavault-omve/www/lang"


def now() -> int:
    """Unix time."""
    return int(time.time())


def today() -> tuple[int, str]:
    """(day of month, weekday as mon..sun)."""
    t = time.localtime()
    return t.tm_mday, ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[t.tm_wday]


def short(text: str) -> str:
    """Last 3 lines on one line, at most 300 characters."""
    return " ".join(" ".join(text.strip().splitlines()[-3:]).split())[:300]


# --- dumps -------------------------------------------------------------------------------------
def docker_active() -> bool:
    """Docker installed and running."""
    return proc.run(["systemctl", "is-active", "-q", "docker"], check=False, quiet=True).rc == 0


def db_containers(running_only: bool) -> list[tuple[str, str]]:
    """(name, omve.backup.db label) of containers with that label."""
    args = [
        "docker",
        "ps",
        "--filter",
        "label=omve.backup.db",
        "--format",
        '{{.Names}}\t{{.Label "omve.backup.db"}}',
    ]
    if not running_only:
        args.insert(2, "-a")
    r = proc.run(args, check=False, quiet=True)
    return [tuple(ln.split("\t", 1)) for ln in r.out.splitlines() if "\t" in ln]  # type: ignore[misc]


def exec_dump(container: str, script: str, out_part: str) -> str | None:
    """docker exec C sh -c SCRIPT > out_part (0600); None when ok, else the error text."""
    fd = os.open(out_part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        r = subprocess.run(
            ["docker", "exec", container, "sh", "-c", script],
            stdout=f,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
    return None if r.returncode == 0 else short(r.stderr) or f"exit {r.returncode}"


def host_path(container: str, path: str) -> str | None:
    """Host path of a path inside a container (through its longest matching mount)."""
    r = proc.run(["docker", "inspect", container], check=False, quiet=True)
    try:
        mounts = json.loads(r.out)[0]["Mounts"]
    except (ValueError, KeyError, IndexError):
        return None
    best = None
    for m in mounts:
        d = m.get("Destination", "")
        if (path == d or path.startswith(d.rstrip("/") + "/")) and (
            best is None or len(d) > len(best["Destination"])
        ):
            best = m
    return best["Source"] + path[len(best["Destination"]) :] if best else None


def sqlite_copy(src: str, dst: str) -> str | None:
    """Consistent copy of a live SQLite database (read-only source); None when ok."""
    try:
        s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        d = sqlite3.connect(dst)
        s.backup(d)
        d.close()
        s.close()
        os.chmod(dst, 0o600)
        return None
    except sqlite3.Error as exc:
        return str(exc)


def finish_dump(part: str, out: str) -> bool:
    """Keep a non-empty dump (rename), else drop it."""
    if os.path.isfile(part) and os.path.getsize(part) > 0:
        os.replace(part, out)
        return True
    if os.path.exists(part):
        os.remove(part)
    return False


def remove(path: str) -> None:
    """Delete a file if it exists."""
    if os.path.lexists(path):
        os.remove(path)


def ensure_dir(path: str) -> None:
    """mkdir -p, 0700."""
    os.makedirs(path, mode=0o700, exist_ok=True)


# --- ZFS + the private tree --------------------------------------------------------------------
def snapshot(pool: str) -> bool:
    """Fresh recursive snapshot (a leftover destroyed first)."""
    destroy(pool)
    return proc.run(["zfs", "snapshot", "-r", f"{pool}@{SNAP}"], check=False).rc == 0


def destroy(pool: str) -> None:
    """Destroy the recursive snapshot."""
    proc.run(["zfs", "destroy", "-r", f"{pool}@{SNAP}"], check=False, quiet=True)


def datasets(pool: str) -> list[str]:
    """Mounted filesystems of a pool, sorted (parents first)."""
    r = proc.run(
        ["zfs", "list", "-H", "-o", "name,mounted", "-r", "-t", "filesystem", pool], check=False, quiet=True
    )
    return sorted(ln.split("\t")[0] for ln in r.out.splitlines() if ln.endswith("\tyes"))


def create_in_namespace(launcher: list[str], archive: str) -> proc.Result:
    """Run `<launcher> nightly _create ARCHIVE` in a private mount namespace (mounts vanish with it)."""
    os.makedirs(TREE, mode=0o700, exist_ok=True)
    return proc.run(
        ["unshare", "-m", "--propagation", "private", *launcher, "nightly", "_create", archive],
        check=False,
        timeout=86400,
    )


def mount_tree() -> None:
    """tmpfs root of the tree (inside the namespace)."""
    proc.run(["mount", "-t", "tmpfs", "-o", "mode=0700,size=1M", "omve-nightly", TREE])


def mount_snapshot(ds: str) -> bool:
    """Mount <ds>@omve-nightly read-only at TREE/<ds> (inside the namespace)."""
    target = f"{TREE}/{ds}"
    if "/" not in ds:
        os.makedirs(target, exist_ok=True)
    elif not os.path.isdir(target):
        return False
    return proc.run(["mount", "-t", "zfs", "-o", "ro", f"{ds}@{SNAP}", target], check=False).rc == 0


def mount_system_path(src: str) -> bool:
    """Bind <src> read-only at TREE/system<src> (inside the namespace); False when it is missing
    or a mount fails (never raises)."""
    target = f"{TREE}/system{src}"
    try:
        if not os.path.isdir(src):
            return False
        os.makedirs(target, exist_ok=True)
    except OSError:
        return False
    if proc.run(["mount", "--bind", src, target], check=False).rc != 0:
        return False
    return proc.run(["mount", "-o", "remount,bind,ro", target], check=False).rc == 0


# --- storage map --------------------------------------------------------------------------------
place_of = disks.place_of
system_disk = disks.system_disk


# --- SnapRAID, mail, files ---------------------------------------------------------------------
def snapraid(conf: str, *args: str) -> proc.Result:
    """snapraid -c CONF ARGS (never raises)."""
    return proc.run(["snapraid", "-c", conf, *args], check=False, timeout=86400)


def text(key: str, **values: str) -> str:
    """A text from SpyTower's language files in the server language (English fallback)."""
    try:
        with open("/etc/omve/language") as f:
            lang = f.read().strip()
    except OSError:
        lang = "en"
    out = key
    for name in ("en", lang):
        try:
            with open(f"{LANG_DIR}/{name}.json") as f:
                out = json.load(f).get(key, out)
        except (OSError, ValueError):
            pass
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out


def mail_root(subject: str, body: str) -> None:
    """mail to root (OMV's notification settings); errors ignored."""
    proc.run(
        ["mail", "-a", "Content-Type: text/plain; charset=UTF-8", "-s", subject, "root"],
        input=body,
        check=False,
    )


def read_json(path: str) -> dict:
    """A JSON file, {} when missing or broken."""
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: str, data: dict, mode: int) -> None:
    """Atomic JSON write with a mode."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def say(line: str) -> None:
    """A line on stdout (the journal of omve-nightly.service)."""
    print(line, flush=True)
