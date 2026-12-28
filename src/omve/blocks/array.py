"""Array tier (hdd type: array): one XFS per disk, OMV mounts, MergerFS, SnapRAID, bind mount,
folders on every data disk, backups on one disk (specs/rebuild/blocks/4-array.md). Part of the
storage block. Reused disks are never formatted; wiping needs wipe: true + the typed array name."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass

from omve.engine.step import Change, Ctx, Step
from omve.errors import (
    E_ARRAY_GONE,
    E_ARRAY_PARITY,
    E_ARRAY_REBUILD,
    E_ARRAY_ROLE,
    E_DISK_BUSY,
    E_DISK_MISSING,
    E_STORAGE_NOTEMPTY,
    E_VERIFY,
    OmveError,
)
from omve.system.omv import NEW_UUID

PACKAGES = ("openmediavault-mergerfs", "openmediavault-snapraid", "xfsprogs", "gdisk")
MERGERFS_OPTIONS = "cache.files=off,dropcacheonclose=true,category.search=ff"
PARITY_SKIPS = "/backups/"  # changes every night: see _skip_check
ARRAY_JSON = "/etc/omve/array.json"
REBUILD_JSON = "/etc/omve/array-rebuild.json"  # replaced disks still to fill from the parity
OMV_DIR = "/srv/dev-disk-by-uuid-"


@dataclass(frozen=True)
class Disk:
    """One array disk of the profile."""

    byid: str
    role: str  # data | parity

    @property
    def part(self) -> str:
        """Its first partition."""
        return f"/dev/disk/by-id/{self.byid}-part1"


def plugin_list(ctx: Ctx, id: str, plugin: str) -> list[dict]:
    """A list from OMV's database that a plugin defines ([] while the plugin is not installed)."""
    if not ctx.sys.apt.installed(plugin):
        return []
    return ctx.sys.omv.confdb_read(id) or []


def hdd(ctx: Ctx):
    """The array part of the profile."""
    return ctx.profile.storage.hdd


def disks(ctx: Ctx) -> list[Disk]:
    """Data disks, then parity disks, in profile order."""
    h = hdd(ctx)
    return [Disk(d, "data") for d in h.data] + [Disk(d, "parity") for d in h.parity]


def label_re(ctx: Ctx) -> re.Pattern[str]:
    """Labels OMVE gives: <name>-dN / <name>-pN."""
    return re.compile(rf"^{re.escape(hdd(ctx).name)}-([dp])([0-9]+)$")


def label(ctx: Ctx, d: Disk) -> str | None:
    """The OMVE label of a prepared disk (XFS on part1), else None."""
    s = ctx.sys.disks
    if not ctx.sys.host.exists(d.part) or s.blkid(d.part, "TYPE") != "xfs":
        return None
    lab = s.blkid(d.part, "LABEL")
    m = label_re(ctx).match(lab)
    if m is None:
        return None
    if m.group(1) != d.role[0]:
        raise OmveError(
            E_ARRAY_ROLE,
            f"{d.byid} is labelled {lab} but the profile has it as {d.role}",
            "OMVE never relabels a disk: fix the profile",
        )
    return lab


def unprepared(ctx: Ctx) -> list[tuple[Disk, str]]:
    """Disks still without their XFS, with their state (free/data); missing/busy raise."""
    status = ctx.sys.zfs.all_status()
    out = []
    for d in disks(ctx):
        if label(ctx, d) is not None:
            continue
        st = ctx.sys.disks.state(d.byid, status)
        if st == "missing":
            raise OmveError(E_DISK_MISSING, f"disk {d.byid} not found")
        if st == "busy":
            raise OmveError(E_DISK_BUSY, f"disk {d.byid} is in use")
        out.append((d, st))
    return out


def next_labels(ctx: Ctx, todo: list[Disk]) -> dict[str, str]:
    """byid -> next free label of its kind (among every label on the machine)."""
    used = set(ctx.sys.disks.labels())
    out: dict[str, str] = {}
    name = hdd(ctx).name
    for d in todo:
        n = 1
        while f"{name}-{d.role[0]}{n}" in used:
            n += 1
        lab = f"{name}-{d.role[0]}{n}"
        used.add(lab)
        out[d.byid] = lab
    return out


# --- a disk that replaces a dead one ------------------------------------------------------------
def gone(ctx: Ctx) -> list[dict]:
    """Disks of the last apply (array.json) whose label no profile disk carries now: they left the
    profile, or came back empty: [{label, role, id, dir}]."""
    text = ctx.sys.files.read_text(ARRAY_JSON)
    info = json.loads(text) if text else {}
    if info.get("name") != hdd(ctx).name:
        return []
    labels = {label(ctx, d) for d in disks(ctx)}
    return [
        x
        for x in info.get("disks", [])
        if x["label"] not in labels and (x.get("dir") or "").startswith(OMV_DIR)
    ]


def replacements(ctx: Ctx, todo: list[Disk]) -> dict[str, dict]:
    """New disk -> the disk it replaces, by role. The new one takes the label and the filesystem UUID
    of the old one, so OMV, MergerFS and SnapRAID need no change."""
    old = gone(ctx)
    out: dict[str, dict] = {}
    for d in sorted(todo, key=lambda d: d.byid not in {x["id"] for x in old}):  # itself, emptied, first
        same = [x for x in old if x["role"] == d.role]
        x = next((x for x in same if x["id"] == d.byid), same[0] if same else None)
        if x is None:
            continue
        if x["id"] != d.byid and ctx.sys.disks.by_id(x["id"]) is not None:
            raise OmveError(
                E_ARRAY_GONE,
                f"{x['id']} ({x['label']}) left the profile but is still connected",
                "to replace it, turn the server off and take it out; to add a disk, keep it in the profile",
            )
        old.remove(x)
        out[d.byid] = x
    for x in old:
        if ctx.sys.disks.by_id(x["id"]) is None and _in_use(ctx, x):
            raise OmveError(
                E_ARRAY_GONE,
                f"{x['id']} ({x['label']}) is not in the profile nor connected, but the array needs it",
                "put its replacement in the profile (README: Replacing a disk of the array)",
            )
    return out


def _in_use(ctx: Ctx, x: dict) -> bool:
    """True when MergerFS or SnapRAID still uses the folder of a disk that is gone."""
    drives = plugin_list(ctx, "conf.service.snapraid.drive", "openmediavault-snapraid")
    branches = ((mergerfs_pool(ctx) or {}).get("paths") or "").split(":")
    return x["dir"] in branches or x["dir"] in {d.get("path") for d in drives}


def rebuild_list(ctx: Ctx) -> list[dict]:
    """Replaced disks still to fill: [{label, role}], data disks first."""
    text = ctx.sys.files.read_text(REBUILD_JSON)
    return sorted(json.loads(text)["disks"] if text else [], key=lambda x: (x["role"], x["label"]))


def _set_rebuild_list(ctx: Ctx, items: list[dict]) -> None:
    """Store the list; the file goes away with the last disk."""
    if items:
        ctx.sys.files.ensure_dir("/etc/omve")
        ctx.sys.files.write_if_changed(REBUILD_JSON, json.dumps({"disks": items}, indent=2) + "\n")
    else:
        ctx.sys.files.remove(REBUILD_JSON)


def _rebuild_check(ctx: Ctx) -> Change | None:
    """No replaced disk is waiting for its content."""
    names = [x["label"] for x in rebuild_list(ctx)]
    if not names:
        return None
    return Change(f"rebuild {', '.join(names)} from the other disks (HOURS: leave the server on)")


def _rebuild_apply(ctx: Ctx) -> None:
    """snapraid fix, disk by disk; then the owner and the ACL, which SnapRAID does not keep."""
    for x in rebuild_list(ctx):
        num = label_re(ctx).match(x["label"]).group(2)  # type: ignore[union-attr]
        parity = "parity" if num == "1" else f"{num}-parity"
        name = x["label"] if x["role"] == "data" else parity
        logfile = f"/var/log/omve/rebuild-{x['label']}.log"
        whole = ctx.sys.disks.snapraid_fix(snapraid_conf(ctx), name, logfile)
        if x["role"] == "data":
            for f in ctx.profile.storage.folders:
                if f.on == "hdd":
                    base = next(disk_dir(ctx, d) for d in disks(ctx) if label(ctx, d) == x["label"])
                    o = f.owner
                    acl = o.group if o.acl else None
                    ctx.sys.files.fix_tree(f"{base}/{f.path}", o.user, o.group, int(o.mode, 8), acl)
        if not whole:
            raise OmveError(
                E_ARRAY_REBUILD,
                f"{x['label']}: some files could not be rebuilt (list: {logfile})",
                f"what could be saved is in place; to go on without the rest: rm {REBUILD_JSON}",
            )
        _set_rebuild_list(ctx, [y for y in rebuild_list(ctx) if y["label"] != x["label"]])


# --- steps 1-3: packages, parity size, disks --------------------------------------------------
def _packages_check(ctx: Ctx) -> Change | None:
    """MergerFS and SnapRAID plugins and the disk tools."""
    missing = [p for p in PACKAGES if not ctx.sys.apt.installed(p)]
    return Change("install " + " ".join(missing)) if missing else None


def _parity_check(ctx: Ctx) -> Change | None:
    """Every parity disk is at least as big as the biggest data disk (check only)."""
    s = ctx.sys.disks
    sizes = {}
    for d in disks(ctx):
        dev = s.by_id(d.byid)
        if dev is None:
            raise OmveError(E_DISK_MISSING, f"disk {d.byid} not found")
        sizes[d.byid] = s.size(dev)
    biggest = max(sizes[d] for d in hdd(ctx).data)
    small = [p for p in hdd(ctx).parity if sizes[p] < biggest]
    if small:
        raise OmveError(
            E_ARRAY_PARITY,
            f"parity disk(s) smaller than the biggest data disk: {', '.join(small)}",
            "a parity disk must be at least as big as every data disk",
        )
    return None


def _disks_check(ctx: Ctx) -> Change | None:
    """Every disk has its labelled XFS; disks with data need wipe: true and the typed name."""
    todo = unprepared(ctx)
    old = replacements(ctx, [d for d, _ in todo])
    if not todo:
        return None
    labs = _labels_for(ctx, [d for d, _ in todo], old)
    dirty = [d.byid for d, st in todo if st == "data"]
    if dirty and not hdd(ctx).wipe:
        raise OmveError(
            E_STORAGE_NOTEMPTY,
            f"disks hold data: {', '.join(dirty)}",
            f"set wipe: true in hdd to ERASE them (array {hdd(ctx).name})",
        )
    text = ", ".join(
        f"{d.byid} -> {labs[d.byid]}" + (f" (replaces {old[d.byid]['id']})" if d.byid in old else "")
        for d, _ in todo
    )
    if dirty:
        return Change(f"ERASE {', '.join(dirty)} and format XFS: {text}", True, hdd(ctx).name)
    return Change(f"format XFS: {text}")


def _labels_for(ctx: Ctx, todo: list[Disk], old: dict[str, dict]) -> dict[str, str]:
    """byid -> label: the one of the replaced disk, or the next free one."""
    fresh = next_labels(ctx, [d for d in todo if d.byid not in old])
    return fresh | {k: x["label"] for k, x in old.items()}


def _disks_apply(ctx: Ctx) -> None:
    """Partition + mkfs.xfs each unprepared disk (confirmation already given). Replaced disks are
    noted first: until they are rebuilt, the nightly job leaves the parity alone."""
    todo = [d for d, _ in unprepared(ctx)]
    old = replacements(ctx, todo)
    labs = _labels_for(ctx, todo, old)
    if old:
        new = [{"label": x["label"], "role": x["role"]} for x in old.values()]
        _set_rebuild_list(ctx, [x for x in rebuild_list(ctx) if x not in new] + new)
    for d in todo:
        uuid = old[d.byid]["dir"].removeprefix(OMV_DIR) if d.byid in old else None
        ctx.sys.disks.prepare_xfs(d.byid, labs[d.byid], uuid)


# --- steps 4-5: OMV mounts --------------------------------------------------------------------
def mntents(ctx: Ctx) -> list[dict]:
    """OMV's mount entries."""
    return ctx.sys.omv.confdb_read("conf.system.filesystem.mountpoint") or []


def fsname(ctx: Ctx, d: Disk) -> str:
    """OMV's name for the disk's filesystem."""
    return f"/dev/disk/by-uuid/{ctx.sys.disks.blkid(d.part, 'UUID')}"


def mntent(ctx: Ctx, d: Disk) -> dict | None:
    """OMV's mount entry of a disk."""
    name = fsname(ctx, d)
    return next((m for m in mntents(ctx) if m.get("fsname") == name), None)


def omv_dir(ctx: Ctx, d: Disk) -> str:
    """The folder OMV mounts a disk on (/srv/dev-disk-by-uuid-<fs uuid>)."""
    return f"{OMV_DIR}{ctx.sys.disks.blkid(d.part, 'UUID')}"


def disk_dir(ctx: Ctx, d: Disk) -> str | None:
    """Where OMV mounts the disk."""
    m = mntent(ctx, d)
    return m.get("dir") if m else None


def mount_step(d: Disk) -> Step:
    """OMV mounts the disk."""

    def check(ctx: Ctx) -> Change | None:
        """A mount entry exists."""
        if label(ctx, d) is None:
            return Change(f"OMV mounts {d.byid} (after formatting)")
        return None if mntent(ctx, d) else Change(f"OMV mounts {label(ctx, d)}")

    def apply(ctx: Ctx) -> None:
        """Guard the empty folder OMV will mount on, then FileSystemMgmt.setMountPoint."""
        from omve.blocks.storage import guard_mountpoint

        guard_mountpoint(ctx, omv_dir(ctx, d))
        ctx.sys.omv.call("FileSystemMgmt", "setMountPoint", {"id": fsname(ctx, d)})

    return Step(f"array.mount:{d.byid}", f"mount {d.byid}", check, apply)


def _all_mounted(ctx: Ctx) -> bool:
    """Every disk directory is a mountpoint."""
    dirs = [disk_dir(ctx, d) for d in disks(ctx)]
    return all(x and ctx.sys.disks.is_mountpoint(x) for x in dirs)


def _array_dirs(ctx: Ctx) -> list[str]:
    """The folder of every disk."""
    return [x for d in disks(ctx) if (x := disk_dir(ctx, d))]


def apply_step(sid: str, title: str, extra, dirs) -> Step:
    """Apply OMV's pending changes; extra(ctx) -> text of what is still missing, or None; dirs(ctx) ->
    folders to mount when OMV had nothing to change (a disk replaced or plugged in again)."""

    def check(ctx: Ctx) -> Change | None:
        """Nothing pending and the extra condition holds."""
        missing = extra(ctx)
        if not ctx.sys.omv.is_dirty() and missing is None:
            return None
        return Change("apply OMV's pending changes" + (f" ({missing})" if missing else ""))

    def apply(ctx: Ctx) -> None:
        """Config.applyChanges, then start the mounts that are not up."""
        ctx.sys.omv.apply_changes()
        for x in dirs(ctx):
            if not ctx.sys.disks.is_mountpoint(x):
                ctx.sys.systemd.start(ctx.sys.systemd.mount_unit(x))

    return Step(sid, title, check, apply)


# --- steps 6-9: MergerFS, SnapRAID --------------------------------------------------------------
def pool_dir(ctx: Ctx) -> str:
    """OMV's MergerFS mount."""
    return f"/srv/mergerfs/{hdd(ctx).name}"


def mergerfs_pool(ctx: Ctx) -> dict | None:
    """OMV's MergerFS pool entry."""
    pools = plugin_list(ctx, "conf.service.mergerfs.pool", "openmediavault-mergerfs")
    return next((p for p in pools if p.get("name") == hdd(ctx).name), None)


def data_dirs(ctx: Ctx) -> list[str]:
    """Mount folders of the data disks (profile order; missing entries left out)."""
    return [x for x in (disk_dir(ctx, d) for d in disks(ctx) if d.role == "data") if x]


def wanted_paths(ctx: Ctx) -> str:
    """MergerFS branches: current ones + every data disk (OMVE never removes a branch)."""
    cur = (mergerfs_pool(ctx) or {}).get("paths") or ""
    return ":".join(sorted(set(filter(None, cur.split(":"))) | set(data_dirs(ctx))))


def _min_free(ctx: Ctx) -> tuple[int, str]:
    """min_free "50G" -> (50, "G")."""
    v = hdd(ctx).min_free
    return int(v[:-1]), v[-1]


def _mergerfs_check(ctx: Ctx) -> Change | None:
    """Pool entry with every data disk, the create policy and the free-space limit."""
    if len(data_dirs(ctx)) < len(hdd(ctx).data):
        return Change(f"MergerFS {hdd(ctx).name} (after the disks are mounted)")
    p = mergerfs_pool(ctx)
    n, unit = _min_free(ctx)
    if (
        p is not None
        and ":".join(sorted(p.get("paths", "").split(":"))) == wanted_paths(ctx)
        and p.get("createpolicy") == hdd(ctx).create_policy
        and int(p.get("minfreespace", -1)) == n
        and p.get("minfreespaceunit") == unit
    ):
        return None
    return Change(f"MergerFS {hdd(ctx).name} over {wanted_paths(ctx).replace(':', ' ')}")


def _mergerfs_apply(ctx: Ctx) -> None:
    """Guard OMV's MergerFS folder, then Mergerfs.set (new or existing entry)."""
    from omve.blocks.storage import guard_mountpoint

    guard_mountpoint(ctx, pool_dir(ctx))
    p = mergerfs_pool(ctx)
    n, unit = _min_free(ctx)
    params = {
        "uuid": p["uuid"] if p else NEW_UUID,
        "name": hdd(ctx).name,
        "paths": wanted_paths(ctx),
        "createpolicy": hdd(ctx).create_policy,
        "minfreespace": n,
        "minfreespaceunit": unit,
        "options": p.get("options", MERGERFS_OPTIONS) if p else MERGERFS_OPTIONS,
    }
    if p and p.get("mntentref"):
        params["mntentref"] = p["mntentref"]
    ctx.sys.omv.call("Mergerfs", "set", params)


UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def live_wanted(ctx: Ctx) -> dict[str, str]:
    """MergerFS runtime settings wanted (xattr name -> value)."""
    n, unit = _min_free(ctx)
    return {
        "user.mergerfs.srcmounts": wanted_paths(ctx),
        "user.mergerfs.minfreespace": str(n * UNITS[unit]),
        "user.mergerfs.category.create": hdd(ctx).create_policy,
    }


def _live_wrong(ctx: Ctx) -> dict[str, str] | None:
    """Runtime settings that differ (None when MergerFS is not mounted)."""
    ctl = f"{pool_dir(ctx)}/.mergerfs"
    f = ctx.sys.files
    if f.xattr_get(ctl, "user.mergerfs.srcmounts") is None:
        return None  # not mounted: OMV mounts it with the stored settings
    out = {}
    for k, v in live_wanted(ctx).items():
        cur = f.xattr_get(ctl, k) or ""
        if k == "user.mergerfs.srcmounts":
            cur = ":".join(sorted(cur.split(":")))
        if cur != v:
            out[k] = v
    return out


def _live_check(ctx: Ctx) -> Change | None:
    """The mounted MergerFS uses every branch and the profile's limits (no remount needed)."""
    wrong = _live_wrong(ctx)
    return (
        Change("MergerFS takes the new settings now: " + ", ".join(k.split(".")[-1] for k in wrong))
        if wrong
        else None
    )


def _live_apply(ctx: Ctx) -> None:
    """setfattr on .mergerfs (srcmounts is set through user.mergerfs.branches)."""
    ctl = f"{pool_dir(ctx)}/.mergerfs"
    for k, v in (_live_wrong(ctx) or {}).items():
        ctx.sys.files.xattr_set(ctl, "user.mergerfs.branches" if k.endswith("srcmounts") else k, v)


def snapraid_array(ctx: Ctx) -> dict | None:
    """OMV's SnapRAID array entry."""
    arrays = plugin_list(ctx, "conf.service.snapraid.array", "openmediavault-snapraid")
    return next((a for a in arrays if a.get("name") == hdd(ctx).name), None)


def root_mntent(ctx: Ctx) -> str | None:
    """OMV's (hidden) mount entry of `/`: the content drive puts /snapraid.content on the system
    disk (T11.2: the plugin writes `content //snapraid.content`; a missing copy is tolerated)."""
    return next((m["uuid"] for m in mntents(ctx) if m.get("dir") == "/"), None)


def wanted_drives(ctx: Ctx) -> list[dict]:
    """SnapRAID drives: every disk + the content drive on the system disk (`/`)."""
    out = []
    for d in disks(ctx):
        m, lab = mntent(ctx, d), label(ctx, d)
        if m is None or lab is None:
            continue
        kind, num = label_re(ctx).match(lab).groups()  # type: ignore[union-attr]
        out.append(
            {
                "mntentref": m["uuid"],
                "name": lab,
                "data": kind == "d",
                "parity": kind == "p",
                "content": kind != "p",
                "paritynum": int(num) if kind == "p" else 1,
            }
        )
    rm = root_mntent(ctx)
    if rm:
        out.append(
            {
                "mntentref": rm,
                "name": f"{hdd(ctx).name}-content",
                "data": False,
                "parity": False,
                "content": True,
                "paritynum": 1,
            }
        )
    return out


def _missing_drives(ctx: Ctx) -> list[dict]:
    """Wanted drives not configured yet."""
    drives = plugin_list(ctx, "conf.service.snapraid.drive", "openmediavault-snapraid")
    have = {d.get("mntentref") for d in drives}
    return [d for d in wanted_drives(ctx) if d["mntentref"] not in have]


def _snapraid_check(ctx: Ctx) -> Change | None:
    """The array and one drive per disk + content drive."""
    if snapraid_array(ctx) is None:
        return Change(f"SnapRAID array {hdd(ctx).name}")
    if root_mntent(ctx) is None:
        return Change("SnapRAID content drive on / (OMV has no mount entry for /: is OMV broken?)")
    if len(wanted_drives(ctx)) < len(disks(ctx)) + 1:
        return Change("SnapRAID drives (after the disks are mounted)")
    missing = _missing_drives(ctx)
    return Change("SnapRAID drives " + ", ".join(d["name"] for d in missing)) if missing else None


def _snapraid_apply(ctx: Ctx) -> None:
    """SnapRaid.setArray, then setDrive per missing drive."""
    arr = snapraid_array(ctx)
    if arr is None:
        ctx.sys.omv.call("SnapRaid", "setArray", {"uuid": NEW_UUID, "name": hdd(ctx).name})
        arr = snapraid_array(ctx)
        if arr is None:
            raise OmveError(E_VERIFY, "SnapRAID array not stored by OMV")
    for d in _missing_drives(ctx):
        ctx.sys.omv.call(
            "SnapRaid", "setDrive", {"uuid": NEW_UUID, "arrayref": arr["uuid"], "paritysplit": False, **d}
        )


def _skip_check(ctx: Ctx) -> Change | None:
    """The parity leaves backups/ out. It rebuilds a dead disk from the others as they were at the last
    sync, and the backups change every night: with them in, each night would cost some files."""
    rules = plugin_list(ctx, "conf.service.snapraid.rule", "openmediavault-snapraid")
    if any(r.get("rule1") == PARITY_SKIPS and not int(r.get("rtype") or 0) for r in rules):
        return None
    return Change(f"SnapRAID leaves {PARITY_SKIPS} out of the parity")


def _skip_apply(ctx: Ctx) -> None:
    """SnapRaid.setRule (rtype 0 = exclude)."""
    ctx.sys.omv.call(
        "SnapRaid", "setRule", {"uuid": NEW_UUID, "rule1": PARITY_SKIPS, "prepend": False, "rtype": 0}
    )


def snapraid_conf(ctx: Ctx) -> str:
    """The SnapRAID config OMV writes for the array."""
    return f"/etc/snapraid/{hdd(ctx).name}.conf"


def _applied_missing(ctx: Ctx) -> str | None:
    """MergerFS mounted and the SnapRAID config written?"""
    if not ctx.sys.disks.is_mountpoint(pool_dir(ctx)):
        return f"{pool_dir(ctx)} not mounted"
    if not ctx.sys.host.exists(snapraid_conf(ctx)):
        return f"{snapraid_conf(ctx)} missing"
    return None


# --- steps 10-13: bind mount, array.json, folders, backups -----------------------------------
def bind_unit(ctx: Ctx) -> tuple[str, str]:
    """(unit name, unit text) of the bind mount of MergerFS at the array mountpoint."""
    sd = ctx.sys.systemd
    mp = hdd(ctx).mountpoint
    req = sd.mount_unit(pool_dir(ctx))
    text = (
        f"[Unit]\nDescription=OMVE array {hdd(ctx).name} at {mp}\nRequires={req}\nAfter={req}\n\n"
        f"[Mount]\nWhat={pool_dir(ctx)}\nWhere={mp}\nType=none\nOptions=bind\n\n"
        "[Install]\nWantedBy=local-fs.target\n"
    )
    return sd.mount_unit(mp), text


def _bind_check(ctx: Ctx) -> Change | None:
    """Unit written, enabled, mounted."""
    unit, text = bind_unit(ctx)
    mp = hdd(ctx).mountpoint
    if (
        ctx.sys.files.read_text(f"/etc/systemd/system/{unit}") == text
        and ctx.sys.systemd.is_enabled(unit)
        and ctx.sys.disks.is_mountpoint(mp)
    ):
        return None
    return Change(f"array {hdd(ctx).name} at {mp}")


def _bind_apply(ctx: Ctx) -> None:
    """Guard the empty mountpoint, write the unit, enable, (re)start."""
    from omve.blocks.storage import guard_mountpoint

    unit, text = bind_unit(ctx)
    mp = hdd(ctx).mountpoint
    if not ctx.sys.disks.is_mountpoint(mp):
        guard_mountpoint(ctx, mp)
    ctx.sys.files.write_if_changed(f"/etc/systemd/system/{unit}", text)
    sd = ctx.sys.systemd
    sd.daemon_reload()
    sd.enable_now(unit)
    if not ctx.sys.disks.is_mountpoint(mp):
        sd.restart(unit)


def array_info(ctx: Ctx) -> dict:
    """/etc/omve/array.json for SpyTower and the banner."""
    out = []
    for d in disks(ctx):
        out.append({"label": label(ctx, d), "role": d.role, "id": d.byid, "dir": disk_dir(ctx, d)})
    h = hdd(ctx)
    return {
        "name": h.name,
        "mountpoint": h.mountpoint,
        "pool": pool_dir(ctx),
        "conf": snapraid_conf(ctx),
        "disks": out,
    }


def _info_check(ctx: Ctx) -> Change | None:
    """The file matches."""
    want = json.dumps(array_info(ctx), indent=2, sort_keys=True) + "\n"
    return None if ctx.sys.files.read_text(ARRAY_JSON) == want else Change(f"write {ARRAY_JSON}")


def _info_apply(ctx: Ctx) -> None:
    """Write it."""
    ctx.sys.files.ensure_dir("/etc/omve")
    ctx.sys.files.write_if_changed(ARRAY_JSON, json.dumps(array_info(ctx), indent=2, sort_keys=True) + "\n")


def folder_step(sid: str, title: str, paths_fn, user: str, group: str, mode: int, acl: str | None) -> Step:
    """Folders (on every data disk) with owner, mode and optional group ACL."""

    def wrong(ctx: Ctx) -> list[str]:
        """Paths not as wanted."""
        f = ctx.sys.files
        return [
            p
            for p in paths_fn(ctx)
            if f.owner_mode(p) != (user, group, mode) or (acl and not f.has_group_acl(p, acl))
        ]

    def check(ctx: Ctx) -> Change | None:
        """All right."""
        if not paths_fn(ctx):
            return Change(f"{title} (after the disks are mounted)")
        bad = wrong(ctx)
        return Change(f"{title}: {user}:{group} {mode:o}" + (f" + ACL {acl}" if acl else "")) if bad else None

    def apply(ctx: Ctx) -> None:
        """mkdir, chown/chmod, setfacl."""
        f = ctx.sys.files
        for p in wrong(ctx):
            f.ensure_dir(p, mode, user, group)
            f.set_owner_mode(p, user, group, mode)
            if acl:
                f.set_group_acl(p, acl)

    return Step(sid, title, check, apply, idle=False)


def backups_disk(ctx: Ctx) -> Disk:
    """The data disk holding backups/ (backups.disk, default the first data disk)."""
    return Disk(ctx.profile.storage.backups.disk or hdd(ctx).data[0], "data")


def folders_on_disks(ctx: Ctx, path: str, subs: tuple[str, ...]) -> list[str]:
    """A folder and its subfolders on every mounted data disk."""
    out = []
    for base in data_dirs(ctx):
        out += [f"{base}/{path}"] + [f"{base}/{path}/{s}" for s in subs]
    return out


def steps(ctx: Ctx) -> Iterator[Step]:
    """Array steps, in order (called by the storage block)."""
    yield Step(
        "array.packages",
        "array plugins",
        _packages_check,
        lambda c: c.sys.apt.install(*[p for p in PACKAGES if not c.sys.apt.installed(p)]),
    )
    yield Step("array.parity-size", "parity disks big enough", _parity_check, lambda c: None, idle=False)
    yield Step("array.disks", "array disks formatted", _disks_check, _disks_apply, idle=False)
    for d in disks(ctx):
        yield mount_step(d)
    yield apply_step(
        "array.apply-mounts",
        "array disks mounted",
        lambda c: None if _all_mounted(c) else "disks not mounted yet",
        _array_dirs,
    )
    yield Step("array.mergerfs", f"MergerFS {hdd(ctx).name}", _mergerfs_check, _mergerfs_apply)
    yield Step("array.snapraid", f"SnapRAID {hdd(ctx).name}", _snapraid_check, _snapraid_apply)
    yield Step("array.parity-skip", "backups/ out of the parity", _skip_check, _skip_apply)
    applied = "MergerFS mounted, SnapRAID configured"
    yield apply_step("array.apply", applied, _applied_missing, lambda c: [pool_dir(c)])
    yield Step("array.mergerfs-live", "MergerFS branches live", _live_check, _live_apply, idle=False)
    yield Step("array.bind", f"array at {hdd(ctx).mountpoint}", _bind_check, _bind_apply, idle=False)
    yield Step("array.info", "array description for SpyTower", _info_check, _info_apply, idle=False)
    for f in ctx.profile.storage.folders:
        if f.on != "hdd":
            continue
        o = f.owner
        yield folder_step(
            f"array.folder:{f.path}",
            f"{f.path} on every data disk",
            lambda c, f=f: folders_on_disks(c, f.path, f.subfolders),
            o.user,
            o.group,
            int(o.mode, 8),
            o.group if o.acl else None,
        )
    from omve.blocks.storage import guard_step

    for d in disks(ctx):
        if label(ctx, d) is not None:
            yield guard_step(omv_dir(ctx, d))
    yield guard_step(pool_dir(ctx))
    yield guard_step(hdd(ctx).mountpoint)
    bd = backups_disk(ctx)
    yield folder_step(
        "array.backups",
        f"backups/ on {bd.byid}",
        lambda c: [f"{x}/backups"] if (x := disk_dir(c, bd)) else [],
        "root",
        "root",
        0o700,
        None,
    )
    yield Step("array.rebuild", "replaced disks rebuilt", _rebuild_check, _rebuild_apply, idle=False)


def shares(ctx: Ctx) -> list:
    """Shares on the array: folders via MergerFS, backups on its own disk."""
    from omve.blocks.storage import ShareSpec

    out = []
    for f in ctx.profile.storage.folders:
        if f.on == "hdd" and f.share:
            out.append(
                ShareSpec(
                    f.share.name,
                    f.share.smb,
                    lambda c: (mergerfs_pool(c) or {}).get("mntentref"),
                    f"{f.path}/",
                    f"array {hdd(ctx).name}/{f.path}",
                )
            )
    bd = backups_disk(ctx)
    out.append(
        ShareSpec(
            "backups", False, lambda c: (mntent(c, bd) or {}).get("uuid"), "backups/", f"{bd.byid}/backups"
        )
    )
    return out
