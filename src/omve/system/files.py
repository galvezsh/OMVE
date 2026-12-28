"""Files on the machine: atomic writes that also fix mode and owner, directories, JSON."""

import grp
import json
import os
import pwd
import stat
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from omve import log
from omve.errors import E_FILE, OmveError


def ids(owner: str, group: str) -> tuple[int, int]:
    """uid and gid of a user and a group name."""
    try:
        return pwd.getpwnam(owner).pw_uid, grp.getgrnam(group).gr_gid
    except KeyError as exc:
        raise OmveError(E_FILE, f"unknown user or group: {exc.args[0]}") from None


def write_atomic(path: Path, data: str | bytes, mode: int = 0o644, uid: int = -1, gid: int = -1) -> None:
    """Write data to path atomically: temp file in the same dir, chmod/chown, fsync, rename."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
            os.fchmod(f.fileno(), mode)
            if uid != -1 or gid != -1:
                os.fchown(f.fileno(), uid, gid)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    dirfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dirfd)
    finally:
        os.close(dirfd)


def read_text(path: Path | str) -> str | None:
    """Text of a file, or None when it does not exist."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def _fix_meta(path: Path, st: os.stat_result, mode: int, uid: int, gid: int) -> bool:
    """Set mode and owner when they differ; True if something changed."""
    changed = False
    if stat.S_IMODE(st.st_mode) != mode:
        os.chmod(path, mode, follow_symlinks=False)
        changed = True
    if (st.st_uid, st.st_gid) != (uid, gid):
        os.chown(path, uid, gid, follow_symlinks=False)
        changed = True
    return changed


def write_if_changed(
    path: Path | str, content: str | bytes, *, mode: int = 0o644, owner: str = "root", group: str = "root"
) -> bool:
    """Make path hold content with mode/owner; True if anything changed (links are replaced)."""
    path = Path(path)
    uid, gid = ids(owner, group)
    data = content.encode() if isinstance(content, str) else content
    try:
        st = path.lstat()
    except FileNotFoundError:
        st = None
    if st is not None and stat.S_ISREG(st.st_mode) and path.read_bytes() == data:
        changed = _fix_meta(path, st, mode, uid, gid)
        if changed:
            log.write(f"FILE {path}: mode/owner fixed")
        return changed
    write_atomic(path, data, mode, uid, gid)
    log.write(f"FILE {path}: written")
    return True


def json_write_if_changed(
    path: Path | str, obj: Any, mode: int = 0o644, owner: str = "root", group: str = "root"
) -> bool:
    """write_if_changed with JSON (sorted keys, 2-space indent, final newline)."""
    text = json.dumps(obj, indent=2, sort_keys=True) + "\n"
    return write_if_changed(path, text, mode=mode, owner=owner, group=group)


def ensure_dir(path: Path | str, mode: int = 0o755, owner: str = "root", group: str = "root") -> bool:
    """Make a directory (parents too) with mode/owner; True if anything changed; a non-dir is E-FILE."""
    path = Path(path)
    uid, gid = ids(owner, group)
    try:
        st = path.lstat()
    except FileNotFoundError:
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, mode)
        os.chown(path, uid, gid)
        log.write(f"DIR {path}: created")
        return True
    if not stat.S_ISDIR(st.st_mode):
        raise OmveError(E_FILE, f"{path} exists and is not a directory", "move it away first")
    return _fix_meta(path, st, mode, uid, gid)


def tree_digest(root: Path | str, items: Sequence[str]) -> dict[str, str]:
    """sha256 of every file under root/<item> (relative path -> hex); missing items give nothing."""
    import hashlib

    base = Path(root)
    out: dict[str, str] = {}
    for item in items:
        top = base / item
        if top.is_file():
            paths = [top]
        else:
            paths = sorted(p for p in top.rglob("*") if p.is_file()) if top.is_dir() else []
        for p in paths:
            if "__pycache__" in p.parts:
                continue
            out[str(p.relative_to(base))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def sync_tree(src: Path | str, dst: Path | str, items: Sequence[str], exec_files: Sequence[str] = ()) -> None:
    """Make dst/<item> an exact copy of src/<item> (root-owned, dirs 0755, files 0644 or 0755)."""
    import shutil

    for item in items:
        target = Path(dst) / item
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
    for rel in tree_digest(src, items):
        s, d = Path(src) / rel, Path(dst) / rel
        ensure_dir(d.parent)
        write_atomic(d, s.read_bytes(), 0o755 if rel in exec_files else 0o644, 0, 0)


def symlink(target: str, link: Path | str) -> bool:
    """Make link point to target (replacing what is there); True if it changed."""
    p = Path(link)
    if p.is_symlink() and os.readlink(p) == target:
        return False
    if p.exists() or p.is_symlink():
        p.unlink()
    p.symlink_to(target)
    return True


def readlink(path: Path | str) -> str | None:
    """Target of a symlink, or None when it is not one."""
    p = Path(path)
    return os.readlink(p) if p.is_symlink() else None


def owner_mode(path: Path | str) -> tuple[str, str, int] | None:
    """(user, group, permission bits incl. setgid) of a path, or None when missing."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    try:
        user = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        user = str(st.st_uid)
    try:
        group = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        group = str(st.st_gid)
    return user, group, stat.S_IMODE(st.st_mode)


def set_owner_mode(path: Path | str, user: str, group: str, mode: int) -> None:
    """chown user:group and chmod mode (setgid included) on one path."""
    uid, gid = ids(user, group)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def has_group_acl(path: Path | str, group: str) -> bool:
    """True when the folder's ACL gives the group rwx, now and by default for new files."""
    from omve.system import proc

    out = proc.run(["getfacl", "-p", str(path)], check=False, quiet=True).out
    lines = {ln.strip() for ln in out.splitlines()}
    return f"group:{group}:rwx" in lines and f"default:group:{group}:rwx" in lines


def set_group_acl(path: Path | str, group: str) -> None:
    """setfacl: the group rwx now and by default (owner rwx, group rwx, others nothing)."""
    from omve.system import proc

    proc.run(
        ["setfacl", "-m", f"g:{group}:rwx", "-d", "-m", f"u::rwx,g::rwx,g:{group}:rwx,o::---", str(path)]
    )


def fix_tree(path: Path | str, user: str, group: str, mode: int, acl: str | None) -> None:
    """Owner, modes (files: mode without x and setgid) and optional group ACL of a whole tree."""
    from omve.system import proc

    top = str(path)
    proc.run(["chown", "-R", "--no-dereference", f"{user}:{group}", top], timeout=86400)
    find = ["find", top, "-type"]
    if acl:  # before the modes: on a file with an ACL, chmod sets what the ACL may give
        proc.run(["setfacl", "-R", "-m", f"g:{acl}:rwX", top], timeout=86400)
        default = f"u::rwx,g::rwx,g:{acl}:rwx,o::---"
        proc.run([*find, "d", "-exec", "setfacl", "-d", "-m", default, "{}", "+"], timeout=86400)
    proc.run([*find, "d", "-exec", "chmod", f"{mode:o}", "{}", "+"], timeout=86400)
    proc.run([*find, "f", "-exec", "chmod", f"{mode & 0o666:o}", "{}", "+"], timeout=86400)


def remove(path: Path | str) -> None:
    """Delete a file if it is there."""
    Path(path).unlink(missing_ok=True)


def is_empty_dir(path: Path | str) -> bool | None:
    """True for an empty folder, False when it holds anything, None when missing."""
    p = Path(path)
    if not p.is_dir():
        return None
    return not any(p.iterdir())


def files_inside(path: Path | str) -> bool:
    """True when the folder holds any file (empty sub-folders do not count)."""
    return any(not p.is_dir() for p in Path(path).rglob("*"))


def remove_empty_tree(path: Path | str) -> None:
    """Remove the empty sub-folders of a folder (the folder itself stays)."""
    for p in sorted(Path(path).rglob("*"), key=lambda q: len(q.parts), reverse=True):
        p.rmdir()


def xattr_get(path: str, name: str) -> str | None:
    """An extended attribute as text, or None when missing or unreadable."""
    try:
        return os.getxattr(path, name).decode()
    except OSError:
        return None


def xattr_set(path: str, name: str, value: str) -> None:
    """Set an extended attribute."""
    os.setxattr(path, name, value.encode())


def list_files(root: Path | str) -> list[str]:
    """Regular files under root, as sorted paths relative to it (links and specials left out)."""
    base = Path(root)
    out = []
    for p in base.rglob("*"):
        if p.is_file() and not p.is_symlink():
            out.append(str(p.relative_to(base)))
    return sorted(out)


def read_bytes(path: Path | str) -> bytes | None:
    """Bytes of a file, None when it does not exist."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def free_bytes(path: Path | str) -> int:
    """Free bytes for root on the filesystem holding path (statvfs)."""
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize
