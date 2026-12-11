"""libvirt through virsh (qemu:///system): storage pools and running guests."""

from omve.system import proc

URI = "qemu:///system"


def _virsh(*args: str, check: bool = True) -> proc.Result:
    """virsh -c qemu:///system ARGS."""
    return proc.run(["virsh", "-c", URI, *args], check=check, quiet=not check)


def pool_info(name: str) -> dict[str, str] | None:
    """pool-info fields (State, Autostart...) + target path, None when the pool is not defined."""
    r = _virsh("pool-info", name, check=False)
    if r.rc != 0:
        return None
    info = {k.strip(): v.strip() for k, _, v in (ln.partition(":") for ln in r.out.splitlines()) if v}
    x = _virsh("pool-dumpxml", name, check=False).out
    start = x.find("<path>")
    info["Target"] = x[start + 6 : x.find("</path>", start)] if start >= 0 else ""
    return info


def pool_define_dir(name: str, target: str) -> None:
    """pool-define-as NAME dir --target TARGET."""
    _virsh("pool-define-as", name, "dir", "--target", target)


def pool_start(name: str) -> None:
    """pool-start."""
    _virsh("pool-start", name)


def pool_autostart(name: str) -> None:
    """pool-autostart."""
    _virsh("pool-autostart", name)


def running() -> list[str]:
    """Names of running guests."""
    return [n for n in _virsh("list", "--name", check=False).out.split() if n]
