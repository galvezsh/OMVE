"""Blocks: what to do, one module per block; each returns Steps from the profile (no subprocess here)."""

from omve.blocks import access, apps, backup, base, dashboard, docker, health, map, preflight, storage, vms
from omve.engine.step import Block

# Fixed order (core.md).
BLOCKS: tuple[Block, ...] = tuple(
    m.BLOCK for m in (preflight, base, access, storage, docker, apps, vms, health, dashboard, backup, map)
)
NAMES: tuple[str, ...] = tuple(b.name for b in BLOCKS)
