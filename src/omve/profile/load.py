"""Read a profile folder: safety checks first (owner, modes, no links), then strict YAML, keys, secrets."""

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from omve.errors import (
    E_PROFILE_DUP,
    E_PROFILE_MISSING,
    E_PROFILE_PERM,
    E_PROFILE_VALUE,
    E_PROFILE_YAML,
    Problem,
)
from omve.profile import keys as sshkeys
from omve.profile import secrets as secretsfile
from omve.profile.secrets import Secrets

SECRET_MODES = (0o600, 0o400)


class StrictLoader(yaml.SafeLoader):
    """safe_load without YAML 1.1 surprises: only true/false are booleans (on/yes/no stay text),
    no octal or sexagesimal numbers (0700 and 01:30 stay text), duplicate keys refused."""


StrictLoader.yaml_implicit_resolvers = {
    first: [r for r in resolvers if r[0] not in ("tag:yaml.org,2002:bool", "tag:yaml.org,2002:int")]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
StrictLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)
StrictLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int", re.compile(r"^[-+]?(?:0|[1-9][0-9]*)$"), list("-+0123456789")
)


class DuplicateKey(yaml.YAMLError):
    """A mapping repeats a key."""

    def __init__(self, key: str, line: int) -> None:
        """Key and 1-based line."""
        self.key, self.line = key, line
        super().__init__(f"{key} given twice (line {line})")


def _construct_mapping(loader: StrictLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    """Like SafeLoader's, but a repeated key is an error."""
    seen: set[Any] = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise DuplicateKey(str(key), key_node.start_mark.line + 1)
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def parse_yaml(file: str, text: str, problems: list[Problem]) -> dict[str, Any] | None:
    """A YAML file that must be a mapping; None (and a problem) otherwise."""
    try:
        data = yaml.load(text, Loader=StrictLoader)
    except DuplicateKey as exc:
        problems.append(Problem(file, exc.key, E_PROFILE_DUP, f"given twice (line {exc.line})"))
        return None
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}" if mark else ""
        problems.append(
            Problem(file, where, E_PROFILE_YAML, f"not valid YAML: {getattr(exc, 'problem', exc)}")
        )
        return None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        problems.append(Problem(file, "", E_PROFILE_YAML, "must be a mapping (key: value lines)"))
        return None
    return data


@dataclass
class RawApp:
    """One apps/<name>/ folder as read (before validation)."""

    name: str
    app: dict[str, Any] | None
    compose: dict[str, Any] | None


@dataclass
class RawProfile:
    """The profile folder as read: parsed YAML, keys, secrets."""

    root: Path
    server: dict[str, Any] | None = None
    storage: dict[str, Any] | None = None
    apps: list[RawApp] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    secrets: Secrets = field(default_factory=Secrets)
    has_secrets_file: bool = False


def check_permissions(root: Path, uid: int | None = None) -> list[Problem]:
    """Every entry owned by root or uid, not group/other-writable, no links; secrets.env 0600/0400."""
    me = os.getuid() if uid is None else uid
    owners = {0, me}
    problems: list[Problem] = []

    def check(path: Path) -> bool:
        """Check one entry; True when it may be walked into."""
        rel = str(path.relative_to(root)) if path != root else "."
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            problems.append(Problem(rel, "", E_PROFILE_PERM, "symbolic links are not allowed in the profile"))
            return False
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            problems.append(Problem(rel, "", E_PROFILE_PERM, "only files and folders are allowed"))
            return False
        if st.st_uid not in owners:
            problems.append(Problem(rel, "", E_PROFILE_PERM, f"owned by uid {st.st_uid}: must be root"))
        if st.st_mode & 0o022:
            problems.append(
                Problem(
                    rel,
                    "",
                    E_PROFILE_PERM,
                    f"mode {stat.S_IMODE(st.st_mode):04o} is writable by others: chmod go-w",
                )
            )
        if rel == secretsfile.FILE and stat.S_IMODE(st.st_mode) not in SECRET_MODES:
            problems.append(
                Problem(
                    rel,
                    "",
                    E_PROFILE_PERM,
                    f"mode {stat.S_IMODE(st.st_mode):04o}: must be 0600 (chmod 600 secrets.env)",
                )
            )
        return stat.S_ISDIR(st.st_mode)

    if check(root):
        for dirpath, dirnames, filenames in os.walk(root):
            for name in sorted(filenames):
                check(Path(dirpath) / name)
            dirnames[:] = [d for d in sorted(dirnames) if check(Path(dirpath) / d)]
    return problems


def _read_apps(root: Path, problems: list[Problem]) -> list[RawApp]:
    """apps/<name>/{app.yaml, compose.yaml} for every app folder."""
    apps: list[RawApp] = []
    base = root / "apps"
    if not base.is_dir():
        return apps
    for folder in sorted(p for p in base.iterdir() if p.is_dir()):
        rel = f"apps/{folder.name}"
        app = compose = None
        if (folder / "compose.yml").exists() or (folder / "docker-compose.yml").exists():
            problems.append(Problem(f"{rel}/compose.yml", "", E_PROFILE_VALUE, "rename it to compose.yaml"))
        for name in ("app.yaml", "compose.yaml"):
            path = folder / name
            if not path.is_file():
                problems.append(Problem(f"{rel}/{name}", "", E_PROFILE_MISSING, "file is missing"))
                continue
            data = parse_yaml(f"{rel}/{name}", path.read_text(encoding="utf-8"), problems)
            if name == "app.yaml":
                app = data
            else:
                compose = data
        apps.append(RawApp(folder.name, app, compose))
    return apps


def _read_keys(root: Path, problems: list[Problem]) -> list[str]:
    """Every key of keys/*.pub as OpenSSH lines (at least one is required)."""
    found: list[str] = []
    folder = root / "keys"
    files = sorted(folder.glob("*.pub")) if folder.is_dir() else []
    for path in files:
        keys, found_problems = sshkeys.parse(f"keys/{path.name}", path.read_text(encoding="utf-8"))
        found += keys
        problems += found_problems
    if not files:
        problems.append(
            Problem("keys/", "", E_PROFILE_MISSING, "no *.pub file: the admin logs in with SSH keys only")
        )
    return found


def read(root: Path) -> tuple[RawProfile, list[Problem]]:
    """Read the whole folder; permission problems stop before any file is read."""
    root = Path(os.path.abspath(root))
    if not root.is_dir():
        return RawProfile(root), [Problem(str(root), "", E_PROFILE_MISSING, "profile folder not found")]
    problems = check_permissions(root)
    if problems:
        return RawProfile(root), problems
    raw = RawProfile(root)
    for name in ("server.yaml", "storage.yaml"):
        path = root / name
        if not path.is_file():
            problems.append(Problem(name, "", E_PROFILE_MISSING, "file is missing"))
            continue
        setattr(raw, name.split(".")[0], parse_yaml(name, path.read_text(encoding="utf-8"), problems))
    raw.apps = _read_apps(root, problems)
    raw.keys = _read_keys(root, problems)
    secrets_path = root / secretsfile.FILE
    if secrets_path.is_file():
        raw.has_secrets_file = True
        raw.secrets, found = secretsfile.parse(secrets_path.read_text(encoding="utf-8"))
        problems += found
    return raw, problems
