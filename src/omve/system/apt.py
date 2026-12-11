"""Debian packages: query, install, remove, update, OMV upgrade (wait_idle is the runner's job)."""

import re

from omve.system import proc

PKG = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,100}(=[A-Za-z0-9.+~:-]{1,100})?$")
DPKG_OPTS = ("-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold")
LONG = 3600


def _names(pkgs: tuple[str, ...]) -> list[str]:
    """Package names, checked (never an option)."""
    if not pkgs:
        raise ValueError("no package given")
    for p in pkgs:
        if not PKG.match(p):
            raise ValueError(f"not a package name: {p!r}")
    return list(pkgs)


def installed(pkg: str) -> bool:
    """True when the package is installed ("install ok installed")."""
    r = proc.run(["dpkg-query", "-W", "-f=${Status}", *_names((pkg,))], check=False)
    return r.rc == 0 and r.out.strip() == "install ok installed"


def version(pkg: str) -> str | None:
    """Installed version of a package, or None."""
    r = proc.run(["dpkg-query", "-W", "-f=${Status}\t${Version}", *_names((pkg,))], check=False)
    status, _, ver = r.out.partition("\t")
    return ver.strip() if r.rc == 0 and status == "install ok installed" else None


def available(pkg: str) -> bool:
    """True when apt has a candidate version for the package."""
    out = proc.run(["apt-cache", "policy", *_names((pkg,))], check=False).out
    m = re.search(r"^\s*Candidate:\s*(\S+)", out, re.MULTILINE)
    return m is not None and m.group(1) != "(none)"


def update() -> None:
    """apt-get update."""
    proc.run(["apt-get", "update"], timeout=LONG)


def install(*pkgs: str) -> None:
    """Install packages, keeping existing config files."""
    proc.run(["apt-get", "install", "-y", *DPKG_OPTS, *_names(pkgs)], timeout=LONG)


def remove(*pkgs: str) -> None:
    """Remove packages."""
    proc.run(["apt-get", "remove", "-y", *_names(pkgs)], timeout=LONG)


def upgrade() -> None:
    """Upgrade the whole system the OMV way (omv-upgrade)."""
    proc.run(["omv-upgrade"], timeout=LONG)


def installed_matching(*patterns: str) -> list[str]:
    """Installed packages whose names match dpkg-query patterns (e.g. "linux-image-*")."""
    for p in patterns:
        if not re.match(r"^[a-z0-9][a-z0-9+.*-]{0,100}$", p):
            raise ValueError(f"not a package pattern: {p!r}")
    r = proc.run(["dpkg-query", "-W", "-f=${Status}\t${Package}\n", *patterns], check=False, quiet=True)
    return sorted(
        pkg
        for status, _, pkg in (line.partition("\t") for line in r.out.splitlines())
        if status == "install ok installed"
    )


def build_deb(src: str, out_dir: str) -> str:
    """dpkg-deb --build of a package tree (root-owned files, xz) into out_dir; returns the .deb path."""
    import re as _re
    from pathlib import Path

    control = (Path(src) / "DEBIAN" / "control").read_text()
    name = _re.search(r"(?m)^Package: (\S+)", control).group(1)  # type: ignore[union-attr]
    ver = _re.search(r"(?m)^Version: (\S+)", control).group(1)  # type: ignore[union-attr]
    deb = f"{out_dir}/{name}_{ver}_all.deb"
    proc.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", src, deb])
    return deb


def install_file(deb: str) -> None:
    """Install a local .deb with its dependencies (apt-get install ./file.deb)."""
    if not deb.startswith("/") or not deb.endswith(".deb"):
        raise ValueError(f"not a .deb path: {deb!r}")
    proc.run(["apt-get", "install", "-y", *DPKG_OPTS, deb], timeout=LONG)
