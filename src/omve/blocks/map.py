"""Block map (last): the storage map, where each thing lives, how it is protected, checked
(change-system-disk.md, design I). Writes /etc/omve/storage-map.json and verifies it."""

import json
import time
from collections.abc import Iterator

from omve import storage_map
from omve.blocks import backup
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import E_MAP_PLACE, OmveError

SYSTEM, FAST, HDD = "system", "fast", "hdd"


def _vdev_words(vdevs) -> list[str]:
    """Unique vdev types of a ZFS tier, in order (mirror, raidz1, stripe...)."""
    out: list[str] = []
    for v in vdevs:
        if v.type not in out:
            out.append(v.type)
    return out


def tier_words(ctx: Ctx, tier: str) -> list[str]:
    """How a tier protects its data: vdev types (ZFS) or parityN (array)."""
    st = ctx.profile.storage
    if tier == FAST:
        return _vdev_words(st.fast.vdevs)
    if st.hdd is None:
        return ["none"]
    if st.hdd.type == "array":
        return [f"parity{len(st.hdd.parity)}"] if st.hdd.parity else ["none"]
    return _vdev_words(st.hdd.vdevs)


def _item(id: str, paths: list[dict], protection: list[str]) -> dict:
    """One map item (protection "none" when empty)."""
    return {"id": id, "paths": paths, "protection": protection or ["none"]}


def _p(path: str, expect: str, label: str | None = None) -> dict:
    """One expected path."""
    return {"path": path, "expect": expect, **({"label": label} if label else {})}


def _backups_place(ctx: Ctx) -> tuple[str, str, str | None]:
    """(folder, tier, array disk label or None) of the backups place."""
    st = ctx.profile.storage
    if st.backups.on == "fast" or st.hdd is None:
        return f"{st.fast.mountpoint}/backups", FAST, None
    if st.hdd.type == "zfs":
        return f"{st.hdd.mountpoint}/backups", HDD, None
    from omve.blocks import array

    bd = array.backups_disk(ctx)
    pl = backup.place(ctx)
    folder = pl[0] if pl else f"{array.omv_dir(ctx, bd)}/backups"
    return folder, HDD, array.label(ctx, bd)


def expected(ctx: Ctx) -> dict:
    """The expected storage map from the profile (only the items that apply)."""
    p = ctx.profile
    st, feat = p.storage, p.server.features
    fm = st.fast.mountpoint
    bk = backup.backup_on(ctx)
    img = ["image"]
    borg = ["borg"] if bk else []
    fast = tier_words(ctx, FAST)
    items = [
        _item("system", [_p("/", SYSTEM)], img),
        _item("omve-state", [_p("/etc/omve", SYSTEM), _p("/var/lib/omve", SYSTEM)], img + borg),
    ]
    if feat.dashboard:
        items.append(_item("events", [_p("/var/lib/omve/events", SYSTEM)], img + borg))
    if feat.docker:
        items.append(_item("docker", [_p("/var/lib/docker", SYSTEM)], []))
    if bk:
        items.append(_item("borg-cache", [_p(f"{backup.CACHE_DIR}/borg", SYSTEM)], []))
    if feat.docker and p.apps:
        items.append(_item("apps", [_p(f"{fm}/apps", FAST)], fast + borg))
    if bk:
        items.append(_item("dumps", [_p(f"{fm}/omve/dumps", FAST)], fast + borg))
    if feat.vms:
        items.append(_item("vms", [_p(f"{fm}/vms", FAST)], fast))
    for f in st.folders:
        tier = FAST if f.on == "fast" else HDD
        base = fm if tier == FAST else st.hdd.mountpoint
        extra = borg if tier == FAST and f.backup is not False else []
        items.append(_item(f"folder:{f.path}", [_p(f"{base}/{f.path}", tier)], tier_words(ctx, tier) + extra))
    folder, tier, label = _backups_place(ctx)
    words = tier_words(ctx, tier)
    items.append(_item("backups", [_p(folder, tier, label)], words))
    if bk:  # the array's parity skips backups/borg/
        array_tier = tier == HDD and st.hdd is not None and st.hdd.type == "array"
        items.append(_item("borg-repo", [_p(f"{folder}/borg", tier, label)], [] if array_tier else words))
    items.append(_item("system-image", [_p(f"{folder}/omvbackup", tier, label)], words))
    if st.hdd is not None and st.hdd.type == "array":
        from omve.blocks import array

        paths = [_p("/snapraid.content", SYSTEM)]
        for d in array.disks(ctx):
            if d.role != "data":
                continue
            where = array.disk_dir(ctx, d) or array.omv_dir(ctx, d)
            paths.append(_p(f"{where}/snapraid.content", HDD, array.label(ctx, d)))
        items.append(_item("snapraid-content", paths, []))
    return {
        "version": storage_map.VERSION,
        "fast_pool": st.fast.pool,
        "hdd_pool": st.hdd.name if st.hdd is not None and st.hdd.type == "zfs" else None,
        "array": st.hdd.name if st.hdd is not None and st.hdd.type == "array" else None,
        "items": items,
    }


# --- steps -------------------------------------------------------------------------------------
def _expected_check(ctx: Ctx) -> Change | None:
    """The file equals the map from the profile."""
    text = ctx.sys.files.read_text(storage_map.EXPECTED)
    try:
        cur = json.loads(text) if text else None
    except ValueError:
        cur = None
    return None if cur == expected(ctx) else Change(f"storage map ({storage_map.EXPECTED})")


def _expected_apply(ctx: Ctx) -> None:
    """Write it (0600)."""
    ctx.sys.files.ensure_dir("/etc/omve")
    ctx.sys.files.json_write_if_changed(storage_map.EXPECTED, expected(ctx), mode=0o600)


def rows(ctx: Ctx) -> list[dict]:
    """Verify the expected map on this machine."""
    d = ctx.sys.disks
    return storage_map.verify(expected(ctx), d.place_of, d.system_disk())


def _verify_check(ctx: Ctx) -> Change | None:
    """plan: wrong places as [WARN]; apply: record the result (/var/lib/omve/storage-map.json,
    by apply: a run record like state.json, never counted as a change), then wrong places stop
    the run (E-MAP-PLACE)."""
    r = rows(ctx)
    wrong = storage_map.wrong_lines(r)
    if ctx.flags.plan:
        for line in wrong:
            ctx.ui.warn(f"storage map: {line}")
        return None
    out = storage_map.result(r, int(time.time()), "apply")
    ctx.sys.files.json_write_if_changed(storage_map.RESULT, out, mode=0o600)
    if wrong:
        raise OmveError(
            E_MAP_PLACE,
            "things are not where they should be:\n  " + "\n  ".join(wrong),
            "a pool or a disk is not mounted? fix it, then omve apply",
        )
    return None


def _never(ctx: Ctx) -> None:
    """Never called: the check always answers None."""


def steps(ctx: Ctx) -> Iterator[Step]:
    """The expected map, then its check."""
    yield Step("map.expected", "storage map", _expected_check, _expected_apply, idle=False)
    yield Step("map.verify", "everything in its place", _verify_check, _never, idle=False)


BLOCK = Block("map", "Storage map", steps)
