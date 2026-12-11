"""Borg: the passphrase only in the environment (from /etc/omve/backup.pass), never in argv."""

import json
import os

from omve.system import proc

PASS_FILE = "/etc/omve/backup.pass"


def env(cache: str | None = None) -> dict[str, str]:
    """Environment for every borg call."""
    e = {
        "BORG_PASSCOMMAND": f"cat {PASS_FILE}",
        "BORG_EXIT_CODES": "modern",
        "BORG_RELOCATED_REPO_ACCESS_IS_OK": "yes",
        "BORG_BASE_DIR": "/root",
    }
    if cache:
        e["BORG_CACHE_DIR"] = cache
    return e


def is_repo(repo: str) -> bool:
    """True when the folder holds a Borg repository."""
    return os.path.isfile(os.path.join(repo, "config"))


def opens(repo: str) -> bool:
    """True when `borg info` opens the repository with the passphrase."""
    return proc.run(["borg", "info", repo], env=env(), check=False, quiet=True).rc == 0


def init(repo: str) -> None:
    """borg init --encryption=repokey-blake2 (key inside the repo, protected by the passphrase)."""
    proc.run(["borg", "init", "--encryption=repokey-blake2", repo], env=env())


def run(*args: str, cache: str | None = None, cwd: str | None = None, timeout: float = 86400) -> proc.Result:
    """borg ARGS (never raises: the nightly job records rc and output)."""
    return proc.run(["borg", *args], env=env(cache), cwd=cwd, check=False, timeout=timeout)


def archives(repo: str, cache: str | None = None) -> int:
    """Number of omve-* archives."""
    r = run("list", "--short", "--glob-archives", "omve-*", repo, cache=cache)
    return len([x for x in r.out.splitlines() if x.strip()]) if r.rc == 0 else 0


def repo_size(repo: str, cache: str | None = None) -> int | None:
    """Deduplicated compressed size of the repository."""
    r = run("info", "--json", repo, cache=cache)
    try:
        return int(json.loads(r.out)["cache"]["stats"]["unique_csize"])
    except (ValueError, KeyError, TypeError):
        return None
