"""Local accounts: lookups, locked service accounts, Samba account flags, sudo rules, sshd."""

import contextlib
import grp
import pwd
import re
from dataclasses import dataclass
from pathlib import Path

from omve.system import proc

NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
NOLOGIN = "/usr/sbin/nologin"


@dataclass(frozen=True)
class User:
    """A local user."""

    name: str
    uid: int
    gid: int
    home: str
    shell: str
    groups: frozenset[str]


def _name(n: str) -> str:
    """An account name, checked (never an option)."""
    if not NAME.match(n):
        raise ValueError(f"not an account name: {n!r}")
    return n


def user(name: str) -> User | None:
    """A user by name, with every group it is in (primary included), or None."""
    try:
        p = pwd.getpwnam(name)
    except KeyError:
        return None
    groups = {g.gr_name for g in grp.getgrall() if name in g.gr_mem}
    with contextlib.suppress(KeyError):
        groups.add(grp.getgrgid(p.pw_gid).gr_name)
    return User(p.pw_name, p.pw_uid, p.pw_gid, p.pw_dir, p.pw_shell, frozenset(groups))


def user_by_uid(uid: int) -> str | None:
    """Name of the user with this uid, or None."""
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return None


def group_gid(name: str) -> int | None:
    """gid of a group, or None."""
    try:
        return grp.getgrnam(name).gr_gid
    except KeyError:
        return None


def group_by_gid(gid: int) -> str | None:
    """Name of the group with this gid, or None."""
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return None


def locked(name: str) -> bool:
    """True when the password of the account is locked (passwd -S field 2 = L)."""
    out = proc.run(["passwd", "-S", _name(name)], quiet=True).out.split()
    return len(out) > 1 and out[1] == "L"


def add_group(name: str, gid: int) -> None:
    """groupadd -g GID NAME."""
    proc.run(["groupadd", "-g", str(gid), _name(name)])


def add_service_user(name: str, uid: int, gid: int) -> None:
    """A service account: no home, no shell, locked, own group."""
    proc.run(
        [
            "useradd",
            "-M",
            "-N",
            "-d",
            "/nonexistent",
            "-s",
            NOLOGIN,
            "-u",
            str(uid),
            "-g",
            str(gid),
            "-c",
            "OMVE service account",
            _name(name),
        ]
    )


def lock(name: str, shell: str | None = None) -> None:
    """Lock the password (and set the shell if given)."""
    proc.run(["usermod", "-L", *(["-s", shell] if shell else []), _name(name)])


def add_to_group(name: str, group: str) -> None:
    """usermod -aG GROUP NAME."""
    proc.run(["usermod", "-aG", _name(group), _name(name)])


def make_home(name: str, home: str) -> None:
    """Home 0700 owned by the user (group users) with /etc/skel's files when new."""
    new = not Path(home).exists()
    proc.run(["install", "-d", "-m", "0700", "-o", _name(name), "-g", "users", home])
    if new:
        proc.run(["cp", "-rT", "/etc/skel", home])
        proc.run(["chown", "-R", f"{name}:users", home])


def home_mode(home: str) -> int | None:
    """Permission bits of a home folder, or None when missing."""
    try:
        return Path(home).stat().st_mode & 0o7777
    except OSError:
        return None


def samba_disabled(name: str) -> bool:
    """True when the user has no Samba account or it is disabled (flag D)."""
    r = proc.run(["pdbedit", "-L", "-w"], check=False, quiet=True)
    for line in r.out.splitlines():
        if line.startswith(f"{name}:"):
            m = re.search(r"\[([A-Z ]*)\]", line)
            return bool(m and "D" in m.group(1))
    return True


def samba_disable(name: str) -> None:
    """smbpasswd -d NAME."""
    proc.run(["smbpasswd", "-d", _name(name)])


def samba_policy(policy: str) -> int | None:
    """Value of a Samba account policy (pdbedit -P), or None when Samba is missing."""
    r = proc.run(["pdbedit", "-P", policy], check=False, quiet=True)
    m = re.search(r"value is:\s*(-?\d+)", r.out + r.err)
    return int(m.group(1)) if m else None


def set_samba_policy(policy: str, value: int) -> None:
    """pdbedit -P POLICY -C VALUE."""
    proc.run(["pdbedit", "-P", policy, "-C", str(value)])


def nopasswd_rules() -> list[str]:
    """Non-comment sudo lines with NOPASSWD in /etc/sudoers and /etc/sudoers.d/*."""
    files = [Path("/etc/sudoers"), *sorted(Path("/etc/sudoers.d").glob("*"))]
    out = []
    for f in files:
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        out += [
            f"{f}: {ln.strip()}"
            for ln in text.splitlines()
            if "NOPASSWD" in ln and not ln.lstrip().startswith("#")
        ]
    return out


def sshd_effective(user: str) -> dict[str, str]:
    """sshd -T for a connection of the user from localhost: keyword -> value."""
    out = proc.run(["sshd", "-T", "-C", f"user={_name(user)},host=localhost,addr=127.0.0.1"], quiet=True).out
    vals: dict[str, str] = {}
    for line in out.splitlines():
        k, _, v = line.partition(" ")
        vals.setdefault(k, v.strip())
    return vals


def sshd_test() -> None:
    """sshd -t (config syntax)."""
    proc.run(["sshd", "-t"])


def first_ip() -> str:
    """First address of hostname -I."""
    out = proc.run(["hostname", "-I"], quiet=True).out.split()
    return out[0] if out else "<server-ip>"
