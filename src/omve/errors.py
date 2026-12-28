"""OMVE errors: every failure is an OmveError with a stable code (tests assert codes, never text)."""

from collections.abc import Sequence
from dataclasses import dataclass

from omve.redact import redact

# Run and engine
E_CMD = "E-CMD"
E_CMD_TIMEOUT = "E-CMD-TIMEOUT"
E_CMD_MISSING = "E-CMD-MISSING"
E_RPC = "E-RPC"
E_VERIFY = "E-VERIFY"
E_BUSY = "E-BUSY"
E_ABORT = "E-ABORT"
E_ORDER = "E-ORDER"
E_STATE = "E-STATE"
E_FILE = "E-FILE"
# Profile
E_PROFILE = "E-PROFILE"
E_PROFILE_MISSING = "E-PROFILE-MISSING"
E_PROFILE_PERM = "E-PROFILE-PERM"
E_PROFILE_YAML = "E-PROFILE-YAML"
E_PROFILE_UNKNOWN = "E-PROFILE-UNKNOWN"
E_PROFILE_VALUE = "E-PROFILE-VALUE"
E_PROFILE_DUP = "E-PROFILE-DUP"
E_PROFILE_RESERVED = "E-PROFILE-RESERVED"
E_SECRET_MISSING = "E-SECRET-MISSING"
# Preflight
E_PREFLIGHT = "E-PREFLIGHT"
E_PREFLIGHT_ROOT = "E-PREFLIGHT-ROOT"
E_PREFLIGHT_OS = "E-PREFLIGHT-OS"
E_PREFLIGHT_OMV = "E-PREFLIGHT-OMV"
E_PREFLIGHT_NET = "E-PREFLIGHT-NET"
E_PREFLIGHT_KVM = "E-PREFLIGHT-KVM"
E_PREFLIGHT_COMPOSE = "E-PREFLIGHT-COMPOSE"
E_PREFLIGHT_DOCKERIO = "E-PREFLIGHT-DOCKERIO"
E_PREFLIGHT_USB = "E-PREFLIGHT-USB"
# Blocks
E_ADMIN_GROUPS = "E-ADMIN-GROUPS"
E_SUDO_NOPASSWD = "E-SUDO-NOPASSWD"
E_ID_CONFLICT = "E-ID-CONFLICT"
E_ZFS_DKMS = "E-ZFS-DKMS"
E_DISK_MISSING = "E-DISK-MISSING"
E_DISK_BUSY = "E-DISK-BUSY"
E_DISK_SYSTEM = "E-DISK-SYSTEM"
E_STORAGE_NOTEMPTY = "E-STORAGE-NOTEMPTY"
E_STORAGE_OVERLAP = "E-STORAGE-OVERLAP"
E_ARRAY_PARITY = "E-ARRAY-PARITY"
E_ARRAY_ROLE = "E-ARRAY-ROLE"
E_ARRAY_GONE = "E-ARRAY-GONE"
E_ARRAY_REBUILD = "E-ARRAY-REBUILD"
E_DOCKER_KEY = "E-DOCKER-KEY"
E_DOCKER_GROUP = "E-DOCKER-GROUP"
E_DOCKER_SECURITY = "E-DOCKER-SECURITY"
E_APP_PRIV = "E-APP-PRIV"
E_APP_SOCK = "E-APP-SOCK"
E_APP_CAP = "E-APP-CAP"
E_APP_DEVICE = "E-APP-DEVICE"
E_APP_HOST = "E-APP-HOST"
E_APP_UNCONFINED = "E-APP-UNCONFINED"
E_BACKUP_NOTREPO = "E-BACKUP-NOTREPO"
E_BACKUP_PASS = "E-BACKUP-PASS"
E_MAP_PLACE = "E-MAP-PLACE"


class OmveError(Exception):
    """Base error: a stable code, a message (secrets masked) and an optional hint."""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        """Store code, redacted message and hint."""
        self.code = code
        self.message = redact(message)
        self.hint = hint
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True)
class Problem:
    """One problem found in the profile or by preflight (file and key may be empty)."""

    file: str
    key: str
    code: str
    text: str


class ProfileError(OmveError):
    """The profile has one or more problems (all of them are listed)."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        """Keep every problem; the error code is the generic E-PROFILE."""
        self.problems = list(problems)
        super().__init__(E_PROFILE, f"{len(self.problems)} problem(s) in the profile")


class PreflightError(OmveError):
    """One or more preflight checks failed."""

    def __init__(self, failed: Sequence[Problem]) -> None:
        """Keep every failed check; the error code is the generic E-PREFLIGHT."""
        self.failed = list(failed)
        super().__init__(E_PREFLIGHT, f"{len(self.failed)} preflight check(s) failed")


class CommandError(OmveError):
    """A command failed: argv (redacted), return code and the tail of its output."""

    def __init__(self, argv: Sequence[str], rc: int, tail: str, code: str = E_CMD, hint: str = "") -> None:
        """Store redacted argv, rc and output tail."""
        self.argv = tuple(redact(a) for a in argv)
        self.rc = rc
        self.tail = redact(tail)
        super().__init__(code, f"{' '.join(self.argv)} failed (rc {rc})", hint)


class RpcError(OmveError):
    """An OMV RPC failed: service, method and OMV's message (redacted)."""

    def __init__(self, service: str, method: str, message: str) -> None:
        """Store service, method and the redacted OMV message."""
        self.service = service
        self.method = method
        super().__init__(E_RPC, f"{service}.{method}: {message}")


class Transient(OmveError):
    """A known temporary failure: the runner retries it. Wraps the original error and keeps its code."""

    def __init__(self, original: OmveError) -> None:
        """Wrap the original error."""
        self.original = original
        super().__init__(original.code, original.message, original.hint)


class VerifyError(OmveError):
    """A step was applied but its check still reports a change."""

    def __init__(self, step_id: str, change: str) -> None:
        """Store the step id and the change still reported."""
        self.step_id = step_id
        self.change = change
        super().__init__(E_VERIFY, f"{step_id}: still not as wanted after apply: {change}")


class Busy(OmveError):
    """The system never became idle (or another OMVE run holds the lock)."""

    def __init__(self, reasons: Sequence[str]) -> None:
        """Store what was still busy."""
        self.reasons = list(reasons)
        super().__init__(E_BUSY, "busy: " + ", ".join(self.reasons))


class Aborted(OmveError):
    """The user answered no, typed a wrong name, or no terminal was there to ask."""

    def __init__(self, message: str) -> None:
        """Store why the run was aborted."""
        super().__init__(E_ABORT, message)


class NeedsReboot(Exception):
    """Not an error: the run stops here and continues after a reboot."""

    def __init__(self, reason: str) -> None:
        """Store why a reboot is needed."""
        self.reason = reason
        super().__init__(reason)
