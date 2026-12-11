"""System adapters: the only code that touches the machine (never reads the profile)."""

from dataclasses import dataclass, field
from types import ModuleType

from omve.system import apt, borg, disks, docker, files, host, omv, systemd, users, virt, zfs
from omve.system.idle import Idle


@dataclass
class Sys:
    """Facade given to steps as ctx.sys: one attribute per adapter (FakeSys mirrors it in tests)."""

    idle: Idle = field(default_factory=Idle)
    host: ModuleType = host
    apt: ModuleType = apt
    omv: ModuleType = omv
    files: ModuleType = files
    disks: ModuleType = disks
    systemd: ModuleType = systemd
    users: ModuleType = users
    zfs: ModuleType = zfs
    docker: ModuleType = docker
    virt: ModuleType = virt
    borg: ModuleType = borg
