"""Block storage: ZFS tiers, fixed places, folders, OMV shares, Samba, mountpoint guards
(specs/rebuild/blocks/3-storage.md). Data safety first: destructive steps need a typed name."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from omve.blocks.base import warn_once
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import (
    E_DISK_BUSY,
    E_DISK_MISSING,
    E_STORAGE_NOTEMPTY,
    E_STORAGE_OVERLAP,
    E_VERIFY,
    OmveError,
)
from omve.system.omv import NEW_UUID

POOL_PROPS = {"compression": "lz4", "atime": "off", "xattr": "sa", "acltype": "posix"}
SMB_DROPIN = "/etc/systemd/system/smbd.service.d/10-omve.conf"
SMB_RESTART = "[Service]\nRestart=on-failure\nRestartSec=30\n"
SMB_SHARE = {
    "enable": True,
    "comment": "OMVE",
    "guest": "no",
    "readonly": False,
    "browseable": True,
    "recyclebin": False,
    "recyclemaxsize": 0,
    "recyclemaxage": 0,
    "hidedotfiles": True,
    "inheritacls": True,
    "inheritpermissions": False,
    "easupport": False,
    "storedosattributes": False,
    "hostsallow": "",
    "hostsdeny": "",
    "audit": False,
    "timemachine": False,
    "extraoptions": "",
}


@dataclass(frozen=True)
class Tier:
    """A ZFS pool OMVE manages (fast always, hdd when type zfs)."""

    pool: str
    mountpoint: str
    vdevs: tuple
    import_: bool
    wipe: bool
    fast: bool


@dataclass(frozen=True)
class Place:
    """A dataset OMVE wants, with its properties, owner and optional share."""

    ds: str
    path: str
    props: dict = field(default_factory=dict, hash=False, compare=False)
    owner: tuple[str, str, int] | None = None
    acl_group: str | None = None
    subfolders: tuple[str, ...] = ()
    share: str | None = None
    smb: bool = False


def tiers(ctx: Ctx) -> list[Tier]:
    """The ZFS pools of the profile."""
    st = ctx.profile.storage
    out = [Tier(st.fast.pool, st.fast.mountpoint, st.fast.vdevs, st.fast.import_, st.fast.wipe, True)]
    if st.hdd is not None and st.hdd.type == "zfs":
        h = st.hdd
        out.append(Tier(h.name, h.mountpoint, h.vdevs, h.import_, h.wipe, False))
    return out


def _vdevs(tier: Tier) -> list[tuple[str, list[str]]]:
    """(type, disks) pairs."""
    return [(v.type, list(v.disks)) for v in tier.vdevs]


def places(ctx: Ctx) -> list[Place]:
    """Every dataset OMVE wants, parents before children."""
    p = ctx.profile
    st, srv = p.storage, p.server
    fp, fm = st.fast.pool, st.fast.mountpoint
    zfs_hdd = st.hdd is not None and st.hdd.type == "zfs"
    out: list[Place] = []
    if p.apps:
        out.append(Place(f"{fp}/apps", f"{fm}/apps", {"compression": "zstd"}))
        for app in p.apps:
            out.append(Place(f"{fp}/apps/{app.name}", f"{fm}/apps/{app.name}"))
            for f in app.folders:
                if f.dataset:
                    out.append(
                        Place(
                            f"{fp}/apps/{app.name}/{f.path}",
                            f"{fm}/apps/{app.name}/{f.path}",
                            dict(f.zfs or ()),
                        )
                    )
    if srv.features.vms:
        out.append(Place(f"{fp}/vms", f"{fm}/vms", {"recordsize": "64K"}))
    out.append(Place(f"{fp}/omve", f"{fm}/omve", owner=("root", "root", 0o700)))
    bk = ("root", "root", 0o700)
    if st.backups.on == "fast":
        out.append(Place(f"{fp}/backups", f"{fm}/backups", owner=bk, share="backups"))
    elif zfs_hdd:
        out.append(Place(f"{st.hdd.name}/backups", f"{st.hdd.mountpoint}/backups", owner=bk, share="backups"))
    for f in st.folders:
        if f.on == "hdd" and not zfs_hdd:
            continue  # array folders: array block
        pool, mp = (fp, fm) if f.on == "fast" else (st.hdd.name, st.hdd.mountpoint)
        parts = f.path.split("/")
        for i in range(1, len(parts)):  # parents of nested folders as plain datasets
            parent = "/".join(parts[:i])
            if not any(pl.ds == f"{pool}/{parent}" for pl in out):
                out.append(Place(f"{pool}/{parent}", f"{mp}/{parent}"))
        o = f.owner
        out.append(
            Place(
                f"{pool}/{f.path}",
                f"{mp}/{f.path}",
                dict(f.zfs or ()),
                (o.user, o.group, int(o.mode, 8)),
                o.group if o.acl else None,
                f.subfolders,
                f.share.name if f.share else None,
                bool(f.share and f.share.smb),
            )
        )
    return out


# --- guard ------------------------------------------------------------------------------------
def guard_mountpoint(ctx: Ctx, mp: str) -> None:
    """Before the first mount: the folder must hold no file; then make it immutable (AC15)."""
    f, d = ctx.sys.files, ctx.sys.disks
    if d.is_mountpoint(mp):
        return
    if f.is_empty_dir(mp) is None:
        f.ensure_dir(mp)
    elif f.files_inside(mp):
        raise OmveError(
            E_STORAGE_NOTEMPTY,
            f"{mp} holds files on the system disk",
            "move them away by hand, then run again",
        )
    else:
        f.remove_empty_tree(mp)
    if not d.immutable(mp):
        d.chattr_immutable(mp)
    ctx.state.put(f"guard:{mp}", True)


def guard_step(mp: str) -> Step:
    """The empty folder under a mountpoint is immutable (nothing writes there if the disk is missing)."""

    def check(ctx: Ctx) -> Change | None:
        """Flag in state; when not mounted, the i attribute is really there."""
        if ctx.sys.disks.is_mountpoint(mp):
            if not ctx.state.get(f"guard:{mp}"):
                warn_once(ctx, f"guard not set on {mp} (mounted before OMVE): export/reboot needed to set it")
            return None
        if ctx.state.get(f"guard:{mp}") and ctx.sys.disks.immutable(mp):
            return None
        return Change(f"protect the empty folder {mp} (immutable)")

    def apply(ctx: Ctx) -> None:
        """Set it while nothing is mounted."""
        guard_mountpoint(ctx, mp)

    return Step(f"storage.guard:{mp}", f"guard {mp}", check, apply, idle=False)


# --- pools ------------------------------------------------------------------------------------
def disk_problems(ctx: Ctx, disks: list[str]) -> tuple[list[str], list[str]]:
    """(disks holding data, problems) for disks about to be used; missing/busy raise."""
    status = ctx.sys.zfs.all_status()
    data = []
    for name in disks:
        s = ctx.sys.disks.state(name, status)
        if s == "missing":
            raise OmveError(E_DISK_MISSING, f"disk {name} not found")
        if s == "busy":
            raise OmveError(E_DISK_BUSY, f"disk {name} is in use (pool, mount or system)")
        if s == "data":
            data.append(name)
    return data, []


def pool_step(tier: Tier) -> Step:
    """The pool exists: imported when found (import: true), else created on free/wiped disks."""
    disks = [d for v in tier.vdevs for d in v.disks]

    def check(ctx: Ctx) -> Change | None:
        """Imported = nothing to do; else import or create (destructive when disks hold data)."""
        z = ctx.sys.zfs
        if z.pool_exists(tier.pool):
            return None
        if tier.import_ and z.importable(tier.pool, disks):
            return Change(f"import pool {tier.pool}")
        data, _ = disk_problems(ctx, disks)
        layout = " + ".join(f"{k} {' '.join(v)}" for k, v in _vdevs(tier))
        if data and not tier.wipe:
            raise OmveError(
                E_STORAGE_NOTEMPTY,
                f"disks hold data: {', '.join(data)}",
                f"set wipe: true for pool {tier.pool} to ERASE them, or import an existing pool",
            )
        if data:
            return Change(f"ERASE {', '.join(data)} and create pool {tier.pool} ({layout})", True, tier.pool)
        return Change(f"create pool {tier.pool} ({layout}) at {tier.mountpoint}")

    def apply(ctx: Ctx) -> None:
        """Guard the mountpoint, then import, or wipe + create."""
        z = ctx.sys.zfs
        guard_mountpoint(ctx, tier.mountpoint)
        pool_id = z.importable(tier.pool, disks) if tier.import_ else ""
        if pool_id:
            z.import_pool(tier.pool, pool_id)
            return
        data, _ = disk_problems(ctx, disks)
        for name in data:
            ctx.sys.disks.wipe(name)
        z.create_pool(tier.pool, tier.mountpoint, _vdevs(tier))

    def verify(ctx: Ctx) -> None:
        """Mounted, and ONLINE (an imported pool may lack a disk: it works, with a warning)."""
        h = ctx.sys.zfs.health(tier.pool)
        if h == "DEGRADED" and tier.import_:
            ctx.ui.warn(f"pool {tier.pool} is DEGRADED: a disk is missing or failing (zpool status)")
            h = "ONLINE"
        if h != "ONLINE" or not ctx.sys.zfs.mounted(tier.pool):
            raise OmveError(E_VERIFY, f"pool {tier.pool} is {h or 'missing'} or not mounted")

    return Step(f"storage.pool:{tier.pool}", f"pool {tier.pool}", check, apply, verify, idle=False)


def grow_step(tier: Tier) -> Step:
    """Vdevs of the profile not yet in the pool are added (cannot be undone: typed confirmation)."""

    def new_vdevs(ctx: Ctx) -> list[tuple[str, list[str]]]:
        """Profile vdevs none of whose disks is in the pool."""
        status = ctx.sys.zfs.status_devices(tier.pool)
        out = []
        for kind, ds in _vdevs(tier):
            inside = [d for d in ds if f"/dev/disk/by-id/{d}" in status]
            if inside and len(inside) != len(ds):
                raise OmveError(E_DISK_BUSY, f"vdev {kind} {' '.join(ds)} is only partly in pool {tier.pool}")
            if not inside:
                out.append((kind, ds))
        return out

    def check(ctx: Ctx) -> Change | None:
        """Nothing new = nothing to do."""
        if not ctx.sys.zfs.pool_exists(tier.pool):
            return None
        new = new_vdevs(ctx)
        if not new:
            return None
        data, _ = disk_problems(ctx, [d for _, ds in new for d in ds])
        if data and not tier.wipe:
            raise OmveError(
                E_STORAGE_NOTEMPTY, f"disks hold data: {', '.join(data)}", "set wipe: true to erase them"
            )
        text = " + ".join(f"{k} {' '.join(ds)}" for k, ds in new)
        return Change(
            f"{'ERASE ' + ', '.join(data) + ' and ' if data else ''}add {text} to pool {tier.pool} "
            "(cannot be undone)",
            True,
            tier.pool,
        )

    def apply(ctx: Ctx) -> None:
        """Wipe the disks with data, zpool add."""
        new = new_vdevs(ctx)
        data, _ = disk_problems(ctx, [d for _, ds in new for d in ds])
        for name in data:
            ctx.sys.disks.wipe(name)
        ctx.sys.zfs.add_vdevs(tier.pool, new)

    return Step(f"storage.grow:{tier.pool}", f"pool {tier.pool} vdevs", check, apply, idle=False)


def pool_props_step(tier: Tier) -> Step:
    """Root dataset properties and mountpoint."""
    want = POOL_PROPS | {"mountpoint": tier.mountpoint}

    def wrong(ctx: Ctx) -> dict[str, str]:
        """Properties that differ."""
        return {k: v for k, v in want.items() if ctx.sys.zfs.get(tier.pool, k) != v}

    def check(ctx: Ctx) -> Change | None:
        """All equal."""
        if not ctx.sys.zfs.pool_exists(tier.pool):
            return Change(f"pool {tier.pool} properties (after the pool)")
        w = wrong(ctx)
        return Change(f"pool {tier.pool}: " + ", ".join(f"{k}={v}" for k, v in w.items())) if w else None

    def apply(ctx: Ctx) -> None:
        """zfs set each."""
        for k, v in wrong(ctx).items():
            ctx.sys.zfs.set_prop(tier.pool, k, "posixacl" if k == "acltype" else v)

    return Step(f"storage.pool-props:{tier.pool}", f"pool {tier.pool} properties", check, apply, idle=False)


def autotrim_step(tier: Tier) -> Step:
    """SSD pools trim by themselves."""

    def check(ctx: Ctx) -> Change | None:
        """autotrim on."""
        if not ctx.sys.zfs.pool_exists(tier.pool):
            return Change(f"autotrim on {tier.pool} (after the pool)")
        return (
            None
            if ctx.sys.zfs.pool_get(tier.pool, "autotrim") == "on"
            else Change(f"autotrim on {tier.pool}")
        )

    return Step(
        f"storage.autotrim:{tier.pool}",
        f"autotrim {tier.pool}",
        check,
        lambda c: c.sys.zfs.pool_set(tier.pool, "autotrim", "on"),
        idle=False,
    )


def cloning_step(tier: Tier) -> Step:
    """Block cloning (instant moves between datasets) after asking; a no is remembered."""
    flag = f"block_cloning_declined:{tier.pool}"

    def check(ctx: Ctx) -> Change | None:
        """Enabled/active, unsupported, or declined before."""
        if not ctx.sys.zfs.pool_exists(tier.pool):
            return Change(f"block cloning on {tier.pool} (after the pool)")
        v = ctx.sys.zfs.pool_get(tier.pool, "feature@block_cloning")
        if v in ("enabled", "active", "") or ctx.state.get(flag):
            return None
        return Change(f"turn on block cloning on {tier.pool}")

    def apply(ctx: Ctx) -> None:
        """Ask; yes -> enable; no -> remember and warn."""
        q = f"Turn on block cloning on {tier.pool} (instant moves between datasets; cannot be undone)?"
        if ctx.ui.ask(q):
            ctx.sys.zfs.pool_set(tier.pool, "feature@block_cloning", "enabled")
        else:
            ctx.state.put(flag, True)
            ctx.ui.warn(f"block cloning stays off on {tier.pool}")

    return Step(f"storage.block-cloning:{tier.pool}", f"block cloning {tier.pool}", check, apply, idle=False)


# --- datasets, owners -------------------------------------------------------------------------
def dataset_step(pl: Place) -> Step:
    """The dataset exists with its properties; never over a folder that holds files."""
    pool = pl.ds.split("/")[0]

    def wrong(ctx: Ctx) -> dict[str, str]:
        """Properties that differ."""
        return {k: v for k, v in pl.props.items() if ctx.sys.zfs.get(pl.ds, k) != v}

    def check(ctx: Ctx) -> Change | None:
        """Exists with every property."""
        z = ctx.sys.zfs
        if not z.pool_exists(pool):
            return Change(f"dataset {pl.ds} (after pool {pool})")
        if not z.exists(pl.ds):
            if ctx.sys.files.is_empty_dir(pl.path) is False and not ctx.sys.disks.is_mountpoint(pl.path):
                raise OmveError(
                    E_STORAGE_OVERLAP,
                    f"{pl.path} already holds files but is not a dataset",
                    f"move its content away by hand; OMVE creates the dataset {pl.ds} there",
                )
            return Change(
                f"dataset {pl.ds}"
                + (f" ({', '.join(f'{k}={v}' for k, v in pl.props.items())})" if pl.props else "")
            )
        w = wrong(ctx)
        return Change(f"{pl.ds}: " + ", ".join(f"{k}={v}" for k, v in w.items())) if w else None

    def apply(ctx: Ctx) -> None:
        """zfs create, or zfs set the differing properties."""
        z = ctx.sys.zfs
        if not z.exists(pl.ds):
            z.create(pl.ds, pl.props)
            return
        for k, v in wrong(ctx).items():
            z.set_prop(pl.ds, k, v)

    return Step(f"storage.dataset:{pl.ds}", f"dataset {pl.ds}", check, apply, idle=False)


def owner_step(pl: Place) -> Step:
    """Owner, mode and (optional) group ACL of the folder and its subfolders."""
    user, group, mode = pl.owner or ("root", "root", 0o755)
    paths = [pl.path] + [f"{pl.path}/{s}" for s in pl.subfolders]

    def wrong(ctx: Ctx) -> list[str]:
        """Paths not as wanted."""
        f = ctx.sys.files
        bad = []
        for p in paths:
            if f.owner_mode(p) != (user, group, mode) or (
                pl.acl_group and not f.has_group_acl(p, pl.acl_group)
            ):
                bad.append(p)
        return bad

    def check(ctx: Ctx) -> Change | None:
        """All paths right."""
        if not ctx.sys.zfs.exists(pl.ds):
            return Change(f"{pl.path}: {user}:{group} {mode:o} (after the dataset)")
        bad = wrong(ctx)
        acl = f" + ACL {pl.acl_group}" if pl.acl_group else ""
        return Change(f"{', '.join(bad)}: {user}:{group} {mode:o}{acl}") if bad else None

    def apply(ctx: Ctx) -> None:
        """mkdir subfolders, chown/chmod, setfacl."""
        f = ctx.sys.files
        for p in wrong(ctx):
            f.ensure_dir(p, mode, user, group)
            f.set_owner_mode(p, user, group, mode)
            if pl.acl_group:
                f.set_group_acl(p, pl.acl_group)

    return Step(f"storage.owner:{pl.ds}", f"owner of {pl.path}", check, apply, idle=False)


# --- OMV --------------------------------------------------------------------------------------
def mntents(ctx: Ctx) -> list[dict]:
    """OMV's mount entries."""
    return ctx.sys.omv.confdb_read("conf.system.filesystem.mountpoint") or []


def mntent_uuid(ctx: Ctx, ds: str) -> str | None:
    """uuid of the mount entry OMV has for a dataset."""
    return next((m["uuid"] for m in mntents(ctx) if m.get("fsname") == ds), None)


def _discover_check(ctx: Ctx, names: list[str]) -> Change | None:
    """OMV knows every dataset that is shared (and the fast pool itself)."""
    if not ctx.sys.zfs.pool_exists(ctx.profile.storage.fast.pool):
        return Change("OMV discovers the datasets (after the pools)")
    missing = [ds for ds in names if mntent_uuid(ctx, ds) is None]
    return Change("OMV discovers " + ", ".join(missing)) if missing else None


def shared_folders(ctx: Ctx) -> list[dict]:
    """OMV's shared folders."""
    return ctx.sys.omv.confdb_read("conf.system.sharedfolder") or []


def share_of(ctx: Ctx, name: str) -> dict | None:
    """A shared folder by name."""
    return next((s for s in shared_folders(ctx) if s.get("name") == name), None)


@dataclass(frozen=True)
class ShareSpec:
    """An OMV shared folder: on which mount entry, at which relative folder, with Samba or not."""

    name: str
    smb: bool
    mntent: Callable[[Ctx], str | None] = field(hash=False, compare=False)
    reldir: str = "/"
    where: str = ""


def zfs_share(pl: Place) -> ShareSpec:
    """The share of a dataset's root."""
    return ShareSpec(pl.share or "", pl.smb, lambda c: mntent_uuid(c, pl.ds), "/", pl.ds)


def share_step(sh: ShareSpec) -> Step:
    """OMV shared folder on the right mount entry and folder."""

    def check(ctx: Ctx) -> Change | None:
        """Exists on the right mount entry."""
        s = share_of(ctx, sh.name)
        uuid = sh.mntent(ctx)
        if (
            s is not None
            and uuid is not None
            and s.get("mntentref") == uuid
            and s.get("reldirpath") == sh.reldir
        ):
            return None
        return Change(f"shared folder {sh.name} on {sh.where}")

    def apply(ctx: Ctx) -> None:
        """ShareMgmt.set."""
        uuid = sh.mntent(ctx)
        if uuid is None:
            raise OmveError(E_VERIFY, f"OMV has no mount entry for {sh.where}", "run omve apply again")
        s = share_of(ctx, sh.name)
        params = {
            "uuid": s["uuid"] if s else NEW_UUID,
            "name": sh.name,
            "reldirpath": sh.reldir,
            "comment": "OMVE",
            "mntentref": uuid,
            "mode": "775",
        }
        ctx.sys.omv.call("ShareMgmt", "set", params)

    return Step(f"storage.share:{sh.name}", f"shared folder {sh.name}", check, apply)


def privs_step(sh: ShareSpec) -> Step:
    """The Samba user may read and write the share."""

    def check(ctx: Ctx) -> Change | None:
        """privileges = [smb.user rw]."""
        s = share_of(ctx, sh.name)
        user = ctx.profile.server.smb.user
        privs = ((s or {}).get("privileges") or {}).get("privilege") or []
        if [(p.get("type"), p.get("name"), int(p.get("perms", 0))) for p in privs] == [("user", user, 7)]:
            return None
        return Change(f"{user} may read and write {sh.name}")

    def apply(ctx: Ctx) -> None:
        """ShareMgmt.setPrivileges."""
        s = share_of(ctx, sh.name)
        if s is None:
            raise OmveError(E_VERIFY, f"shared folder {sh.name} missing")
        privs = [{"type": "user", "name": ctx.profile.server.smb.user, "perms": 7}]
        ctx.sys.omv.call("ShareMgmt", "setPrivileges", {"uuid": s["uuid"], "privileges": privs})

    return Step(f"storage.share-privs:{sh.name}", f"rights on {sh.name}", check, apply)


def smb_share_step(sh: ShareSpec) -> Step:
    """Samba share for the shared folder."""

    def check(ctx: Ctx) -> Change | None:
        """A Samba share points at it."""
        s = share_of(ctx, sh.name)
        shares = ctx.sys.omv.confdb_read("conf.service.smb.share") or []
        if s is not None and any(x.get("sharedfolderref") == s["uuid"] for x in shares):
            return None
        return Change(f"Samba share {sh.name}")

    def apply(ctx: Ctx) -> None:
        """SMB.setShare."""
        s = share_of(ctx, sh.name)
        if s is None:
            raise OmveError(E_VERIFY, f"shared folder {sh.name} missing")
        ctx.sys.omv.call("SMB", "setShare", {"uuid": NEW_UUID, "sharedfolderref": s["uuid"], **SMB_SHARE})

    return Step(f"storage.smb-share:{sh.name}", f"Samba share {sh.name}", check, apply)


def share_steps(sh: ShareSpec) -> Iterator[Step]:
    """Shared folder, then (Samba) rights and Samba share."""
    yield share_step(sh)
    if sh.smb:
        yield privs_step(sh)
        yield smb_share_step(sh)


def _smb_check(ctx: Ctx) -> Change | None:
    """Samba on, with authentication audit lines (SpyTower Eventos)."""
    s = ctx.sys.omv.call("SMB", "getSettings") or {}
    if s.get("enable") and "auth_audit" in (s.get("extraoptions") or ""):
        return None
    return Change("Samba on (with login audit)")


def _smb_apply(ctx: Ctx) -> None:
    """SMB.setSettings with enable and the audit line."""
    s = dict(ctx.sys.omv.call("SMB", "getSettings") or {})
    extra = s.get("extraoptions") or ""
    if "auth_audit" not in extra:
        line = f"log level = {s.get('loglevel', 0)} auth_audit:2"
        extra = f"{extra}\n{line}" if extra.strip() else line
    s.update(enable=True, extraoptions=extra)
    ctx.sys.omv.call("SMB", "setSettings", s)


def _smb_restart_check(ctx: Ctx) -> Change | None:
    """systemd starts Samba again when it fails. OMV restarts it several times in a second when shares
    change; now and then one of them hangs, and Samba's own unit would stay down for good."""
    return None if ctx.sys.files.read_text(SMB_DROPIN) == SMB_RESTART else Change("restart Samba if it fails")


def _smb_restart_apply(ctx: Ctx) -> None:
    """Write the drop-in."""
    ctx.sys.files.ensure_dir(SMB_DROPIN.rsplit("/", 1)[0])
    ctx.sys.files.write_if_changed(SMB_DROPIN, SMB_RESTART)
    ctx.sys.systemd.daemon_reload()


def _smb_running_check(ctx: Ctx) -> Change | None:
    """Samba is really running."""
    return None if ctx.sys.systemd.is_active("smbd.service") else Change("start Samba (it is not running)")


def _smb_running_apply(ctx: Ctx) -> None:
    """A clean restart (also of one that hangs while starting)."""
    ctx.sys.systemd.reset_failed("smbd.service")
    ctx.sys.systemd.restart("smbd.service")


def steps(ctx: Ctx) -> Iterator[Step]:
    """Pools, datasets, owners, OMV discovery, shares, apply, guards."""
    ts = tiers(ctx)
    for t in ts:
        yield pool_step(t)
        yield grow_step(t)
        yield pool_props_step(t)
        if t.fast:
            yield autotrim_step(t)
        yield cloning_step(t)
    pls = places(ctx)
    for pl in pls:
        yield dataset_step(pl)
    for pl in pls:
        if pl.owner is not None or pl.subfolders or pl.acl_group:
            yield owner_step(pl)
    is_array = ctx.profile.storage.hdd is not None and ctx.profile.storage.hdd.type == "array"
    shared = [pl for pl in pls if pl.share]
    names = [pl.ds for pl in shared] + ([ctx.profile.storage.fast.pool] if is_array else [])
    if names:
        yield Step(
            "storage.discover",
            "OMV knows the datasets",
            lambda c: _discover_check(c, names),
            lambda c: c.sys.omv.call("Zfs", "doDiscover", {"addMissing": True, "deleteStale": False}),
        )
    specs = [zfs_share(pl) for pl in shared]
    if is_array:
        from omve.blocks import array

        yield from array.steps(ctx)
        specs += array.shares(ctx)
    smb = any(sh.smb for sh in specs)
    if smb:
        yield Step("storage.smb-restart", "Samba restart on failure", _smb_restart_check, _smb_restart_apply)
        yield Step("storage.smb-on", "Samba on", _smb_check, _smb_apply)
    for sh in specs:
        yield from share_steps(sh)
    yield Step(
        "storage.apply",
        "OMV changes applied",
        lambda c: Change("apply OMV's pending changes") if c.sys.omv.is_dirty() else None,
        lambda c: c.sys.omv.apply_changes(),
    )
    if smb:
        yield Step("storage.smb-running", "Samba running", _smb_running_check, _smb_running_apply)
    for t in ts:
        yield guard_step(t.mountpoint)


BLOCK = Block("storage", "Storage: pools, folders, shares", steps)
