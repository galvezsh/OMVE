"""OpenMediaVault adapter: RPC in-process, config database reads, applying changes, salt deploys."""

import contextlib
import io
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from omve import log
from omve.errors import E_RPC, OmveError, RpcError, Transient
from omve.system import proc

NEW_UUID = "fa4b1c66-ef79-11e5-87a0-0002b3a176b4"
ENGINED = Path("/usr/sbin/omv-engined")
TRANSIENT_RUNTIME = ("socket connection broken", "failed to connect")


def _load_rpc() -> tuple[Callable[..., Any], type[Exception]]:
    """OMV's own Python RPC client (only on an OMV server)."""
    from openmediavault.rpc import RpcException, call  # type: ignore[import-not-found]

    return call, RpcException


rpc_loader: Callable[[], tuple[Callable[..., Any], type[Exception]]] = _load_rpc


def installed() -> bool:
    """True when OpenMediaVault is installed."""
    return ENGINED.exists()


def call(service: str, method: str, params: Any = None, *, secret: bool = False) -> Any:
    """Call an OMV RPC as admin; params None = {}. Errors -> RpcError, or Transient when temporary."""
    rpc, rpc_exception = rpc_loader()
    params = {} if params is None else params
    shown = "(params hidden)" if secret else json.dumps(params, sort_keys=True)
    log.write(f"RPC {service}.{method} {shown}")
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed):  # OMV prints the whole response on error
            result = rpc(service, method, params)
    except rpc_exception as exc:
        error: OmveError = RpcError(service, method, "(hidden)" if secret else str(exc))
        raise Transient(error) if proc.is_transient(str(exc)) else error from None
    except RuntimeError as exc:
        error = RpcError(service, method, str(exc))
        if str(exc).lower().startswith(TRANSIENT_RUNTIME):
            raise Transient(error) from None
        raise error from None
    except (OSError, ValueError) as exc:  # socket timeout, broken JSON
        raise Transient(RpcError(service, method, f"invalid RPC response: {exc}")) from None
    if not secret:
        log.write(f"  -> {json.dumps(result, sort_keys=True)[:2000]}")
    return result


def confdb_read(id: str, uuid: str | None = None, *, secret: bool = False) -> Any:
    """Read OMV's configuration database: omv-confdbadm read [--uuid U] ID -> JSON (secret: the
    answer holds a password, so it is not logged)."""
    argv = ["omv-confdbadm", "read", *(["--uuid", uuid] if uuid else []), id]
    return json.loads(proc.run(argv, secret=secret).out or "null")


def is_dirty() -> bool:
    """True when OMV has configuration changes not applied yet."""
    return bool(call("Config", "isDirty"))


def apply_changes() -> None:
    """Apply every pending change (Config.applyChanges); OMV must not be dirty afterwards."""
    call("Config", "applyChanges", {"modules": [], "force": False})
    if is_dirty():
        raise Transient(OmveError(E_RPC, "Config.applyChanges finished but changes are still pending"))


def deploy(*modules: str) -> None:
    """Deploy salt states: omv-salt deploy run --quiet <modules>."""
    if not modules:
        raise ValueError("deploy needs at least one module")
    proc.run(["omv-salt", "deploy", "run", "--quiet", *modules], timeout=1800)


def stage_prepare() -> None:
    """omv-salt stage run prepare (regenerates OMV's salt pillar)."""
    proc.run(["omv-salt", "stage", "run", "prepare"], timeout=1800)


def confdb_update(id: str, obj: Any) -> None:
    """Store an object in OMV's configuration database (omv-confdbadm update ID JSON)."""
    proc.run(["omv-confdbadm", "update", id, json.dumps(obj, separators=(",", ":"))])


def run_installer(script: bytes) -> None:
    """Run a downloaded installer script with bash in a private temp dir (its sha256 is logged)."""
    import hashlib
    import tempfile

    log.write(f"installer sha256 {hashlib.sha256(script).hexdigest()}")
    with tempfile.TemporaryDirectory(prefix="omve-") as tmp:
        os.chmod(tmp, 0o700)
        path = Path(tmp) / "install"
        path.write_bytes(script)
        proc.run(["bash", "./install"], cwd=tmp, timeout=3600)


def tool(*argv: str, timeout: float = 3600) -> str:
    """Run one of OMV's own tools (omv-upgrade, omv-installproxmox, omv-removekernels...)."""
    if not argv or not argv[0].startswith("omv-"):
        raise ValueError(f"not an OMV tool: {argv!r}")
    return proc.run(list(argv), timeout=timeout).out
