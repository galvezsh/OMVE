"""Block backup: Borg repository in the backups place, OMV's view of it, /etc/omve/nightly.json and
the nightly timer (specs/rebuild/blocks/7-backup-nightly.md). Runs with features.backup or an array
(the nightly job also syncs SnapRAID parity)."""

import json
from collections.abc import Iterator

from omve.blocks.base import warn_once
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import E_BACKUP_NOTREPO, E_BACKUP_PASS, OmveError
from omve.system.omv import NEW_UUID

PASS_FILE = "/etc/omve/backup.pass"
CACHE_DIR = "/var/cache/omve"  # on the system disk (0.20); Borg's cache in CACHE_DIR/borg
SYSTEM_STATE = ["/etc/omve", "/var/lib/omve", "/etc/openmediavault"]  # copied by the nightly Borg
CONF = "/etc/omve/nightly.json"
SERVICE = "/etc/systemd/system/omve-nightly.service"
TIMER = "/etc/systemd/system/omve-nightly.timer"
SHARE = "omve-backups"
PACKAGES = ("borgbackup", "openmediavault-borgbackup")
SERVICE_TEXT = """[Unit]
Description=OMVE: nightly backups and parity
After=zfs-mount.service docker.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/omve nightly run
Nice=10
IOSchedulingClass=idle
"""


def backup_on(ctx: Ctx) -> bool:
    """features.backup."""
    return ctx.profile.server.features.backup


def is_array(ctx: Ctx) -> bool:
    """The hdd tier is an array."""
    h = ctx.profile.storage.hdd
    return h is not None and h.type == "array"


# --- the backups place -------------------------------------------------------------------------
def place(ctx: Ctx) -> tuple[str, str, str] | None:
    """(folder, OMV mount entry key, path of the folder inside that mount) of the backups place;
    None while an array disk is not mounted yet."""
    st = ctx.profile.storage
    if st.backups.on == "fast" or st.hdd is None:
        return f"{st.fast.mountpoint}/backups", f"ds:{st.fast.pool}/backups", ""
    if st.hdd.type == "zfs":
        return f"{st.hdd.mountpoint}/backups", f"ds:{st.hdd.name}/backups", ""
    from omve.blocks import array

    bd = array.backups_disk(ctx)
    d = array.disk_dir(ctx, bd)
    if d is None:
        return None
    return f"{d}/backups", f"disk:{bd.byid}", "backups/"


def repo(ctx: Ctx) -> str | None:
    """<backups place>/borg."""
    p = place(ctx)
    return f"{p[0]}/borg" if p else None


def place_mntent(ctx: Ctx) -> str | None:
    """uuid of the OMV mount entry holding the backups place."""
    p = place(ctx)
    if p is None:
        return None
    kind, _, what = p[1].partition(":")
    if kind == "ds":
        from omve.blocks.storage import mntent_uuid

        return mntent_uuid(ctx, what)
    from omve.blocks import array

    return (array.mntent(ctx, array.Disk(what, "data")) or {}).get("uuid")


# --- 1-5b ----------------------------------------------------------------------------------------
def _packages_check(ctx: Ctx) -> Change | None:
    """Borg and OMV's Borg plugin."""
    missing = [p for p in PACKAGES if not ctx.sys.apt.installed(p)]
    return Change("install " + " ".join(missing)) if missing else None


def passphrase(ctx: Ctx) -> str:
    """BACKUP_PASSPHRASE (the validator requires it with features.backup)."""
    return ctx.profile.secrets["BACKUP_PASSPHRASE"]


def _pass_check(ctx: Ctx) -> Change | None:
    """The file holds the passphrase, 0600 root."""
    f = ctx.sys.files
    if f.read_text(PASS_FILE) == passphrase(ctx) and f.owner_mode(PASS_FILE) == ("root", "root", 0o600):
        return None
    return Change("backup passphrase file")


def _pass_apply(ctx: Ctx) -> None:
    """Write it 0600."""
    ctx.sys.files.ensure_dir("/etc/omve")
    ctx.sys.files.write_if_changed(PASS_FILE, passphrase(ctx), mode=0o600)


def _repo_check(ctx: Ctx) -> Change | None:
    """The repository exists and opens with the passphrase."""
    r = repo(ctx)
    if r is None:
        return Change("Borg repository (after the array disks are mounted)")
    b = ctx.sys.borg
    if not b.is_repo(r):
        if ctx.sys.files.files_inside(r):
            raise OmveError(
                E_BACKUP_NOTREPO,
                f"{r} holds files but no Borg repository",
                "move them away or point backups: somewhere else",
            )
        return Change(f"new encrypted Borg repository in {r}")
    if not b.opens(r):
        raise OmveError(
            E_BACKUP_PASS,
            f"the Borg repository in {r} does not open with BACKUP_PASSPHRASE",
            "put the passphrase it was made with in secrets.env",
        )
    return None


def _repo_apply(ctx: Ctx) -> None:
    """mkdir 0700, borg init."""
    r = repo(ctx)
    assert r is not None
    ctx.sys.files.ensure_dir(r, 0o700)
    ctx.sys.borg.init(r)


def backup_share(ctx: Ctx):
    """The OMV share omve-backups on the repository folder (no Samba)."""
    from omve.blocks.storage import ShareSpec

    p = place(ctx)
    rel = (p[2] if p else "") + "borg/"
    return ShareSpec(SHARE, False, place_mntent, rel, "borg repository")


def _share_uuid(ctx: Ctx) -> str | None:
    """uuid of the share omve-backups."""
    shares = ctx.sys.omv.confdb_read("conf.system.sharedfolder") or []
    return next((s["uuid"] for s in shares if s.get("name") == SHARE), None)


def _omv_repo_check(ctx: Ctx) -> Change | None:
    """OMV's Borg plugin knows the repository (to browse and restore from the web UI)."""
    sf = _share_uuid(ctx)
    repos = ctx.sys.omv.confdb_read("conf.service.borgbackup.repo", secret=True) or []
    if sf and any(r.get("sharedfolderref") == sf for r in repos):
        return None
    return Change("OMV's Borg plugin knows the repository")


def _omv_repo_apply(ctx: Ctx) -> None:
    """BorgBackup.setRepo with skipinit (its own init would leave a keyfile on the system disk)."""
    ctx.sys.omv.call(
        "BorgBackup",
        "setRepo",
        {
            "uuid": NEW_UUID,
            "name": "omve",
            "type": "local",
            "uri": "",
            "sharedfolderref": _share_uuid(ctx),
            "passphrase": passphrase(ctx),
            "encryption": True,
            "skipinit": True,
            "storquota": "",
        },
        secret=True,
    )
    ctx.sys.omv.apply_changes()


def backed_up_bytes(ctx: Ctx) -> int:
    """Used bytes of the fast pool minus the skipped datasets."""
    z = ctx.sys.zfs
    total = z.get_bytes(ctx.profile.storage.fast.pool, "used")
    for ds in skip(ctx):
        if z.exists(ds):
            total -= z.get_bytes(ds, "used")
    return max(total, 0)


def _space_check(ctx: Ctx) -> Change | None:
    """Room for the first archive (warning only)."""
    r = repo(ctx)
    if r is None or ctx.sys.borg.is_repo(r) or not ctx.sys.host.exists(r.rsplit("/", 1)[0]):
        return None
    need = int(backed_up_bytes(ctx) * 1.2)
    free = ctx.sys.files.free_bytes(r.rsplit("/", 1)[0])
    if free < need:
        gib = 1024**3
        warn_once(
            ctx,
            f"the backups place has {free / gib:.1f} GiB free; the first backup needs about "
            f"{need / gib:.1f} GiB (choose another disk with storage.yaml backups.disk)",
        )
    return None


# --- 6-7: nightly.json, timer --------------------------------------------------------------------
def skip(ctx: Ctx) -> list[str]:
    """Datasets of the fast pool not backed up."""
    st = ctx.profile.storage
    fp = st.fast.pool
    out = []
    out.append(f"{fp}/vms")
    for f in st.folders:
        if f.on == "fast" and f.backup is False:
            out.append(f"{fp}/{f.path}")
    for app in ctx.profile.apps:
        for x in app.folders:
            if x.dataset and not x.backup:
                out.append(f"{fp}/apps/{app.name}/{x.path}")
    return out


def nightly_conf(ctx: Ctx) -> dict:
    """/etc/omve/nightly.json (keys read by nightly.py and SpyTower)."""
    p = ctx.profile
    fm = p.storage.fast.mountpoint
    b = p.server.backup
    out: dict = {
        "backup": {
            "enabled": backup_on(ctx),
            "repo": repo(ctx) or "",
            "pools": [p.storage.fast.pool],
            "skip": skip(ctx),
            "exclude": list(b.exclude),
            "keep": {"daily": b.keep.daily, "weekly": b.keep.weekly, "monthly": b.keep.monthly},
            "check_day": b.check_day,
            "dumps": f"{fm}/omve/dumps",
            "cache": f"{CACHE_DIR}/borg",
            "system": list(SYSTEM_STATE) if backup_on(ctx) else [],
        },
        "parity": {"enabled": False},
    }
    if is_array(ctx):
        from omve.blocks import array

        h = p.storage.hdd
        out["parity"] = {
            "enabled": True,
            "name": h.name,
            "conf": array.snapraid_conf(ctx),
            "delete_threshold": h.delete_threshold,
            "scrub": {
                "percent": h.scrub.percent,
                "older_days": h.scrub.older_days,
                "weekday": h.scrub.weekday,
            },
            "ignore": "backups/",
        }
    return out


def _conf_check(ctx: Ctx) -> Change | None:
    """File equal."""
    text = ctx.sys.files.read_text(CONF)
    try:
        cur = json.loads(text) if text else None
    except ValueError:
        cur = None
    return None if cur == nightly_conf(ctx) else Change(f"nightly job settings ({CONF})")


def _conf_apply(ctx: Ctx) -> None:
    """Write it."""
    ctx.sys.files.json_write_if_changed(CONF, nightly_conf(ctx))


def timer_text(ctx: Ctx) -> str:
    """omve-nightly.timer."""
    return (
        f"[Unit]\nDescription=OMVE: nightly backups and parity\n\n[Timer]\n"
        f"OnCalendar=*-*-* {ctx.profile.server.backup.time}:00\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )


def _timer_check(ctx: Ctx) -> Change | None:
    """Units equal, timer enabled and active."""
    f, s = ctx.sys.files, ctx.sys.systemd
    if (
        f.read_text(SERVICE) == SERVICE_TEXT
        and f.read_text(TIMER) == timer_text(ctx)
        and s.is_enabled("omve-nightly.timer")
        and s.is_active("omve-nightly.timer")
    ):
        return None
    return Change(f"nightly job every day at {ctx.profile.server.backup.time}")


def _timer_apply(ctx: Ctx) -> None:
    """Write, reload, enable, restart."""
    f, s = ctx.sys.files, ctx.sys.systemd
    f.write_if_changed(SERVICE, SERVICE_TEXT)
    f.write_if_changed(TIMER, timer_text(ctx))
    s.daemon_reload()
    s.enable_now("omve-nightly.timer")
    s.restart("omve-nightly.timer")


def _never(ctx: Ctx) -> None:
    """Check-only."""
    raise AssertionError("check-only step")


def _cache_check(ctx: Ctx) -> Change | None:
    """/var/cache/omve 0700 root."""
    if ctx.sys.files.owner_mode(CACHE_DIR) == ("root", "root", 0o700):
        return None
    return Change(f"{CACHE_DIR} (0700 root)")


def _cache_apply(ctx: Ctx) -> None:
    """Make it."""
    ctx.sys.files.ensure_dir(CACHE_DIR, 0o700)
    ctx.sys.files.set_owner_mode(CACHE_DIR, "root", "root", 0o700)


def steps(ctx: Ctx) -> Iterator[Step]:
    """Borg (features.backup), then the job settings and timer."""
    from omve.blocks.storage import share_steps

    if backup_on(ctx):
        yield Step(
            "backup.packages",
            "Borg",
            _packages_check,
            lambda c: c.sys.apt.install(*[p for p in PACKAGES if not c.sys.apt.installed(p)]),
        )
        yield Step("backup.passphrase", "backup passphrase", _pass_check, _pass_apply, idle=False)
        yield Step("backup.cache", f"Borg cache folder {CACHE_DIR}", _cache_check, _cache_apply, idle=False)
        yield Step("backup.space", "room for the backups", _space_check, _never, idle=False)
        yield Step("backup.repo", "Borg repository", _repo_check, _repo_apply, idle=False)
        yield from share_steps(backup_share(ctx))
        yield Step("backup.omv-repo", "repository in OMV", _omv_repo_check, _omv_repo_apply)
    yield Step("backup.conf", "nightly job settings", _conf_check, _conf_apply, idle=False)
    yield Step("backup.timer", "nightly job timer", _timer_check, _timer_apply, idle=False)


def enabled(ctx: Ctx) -> bool:
    """features.backup or an array (parity sync)."""
    return backup_on(ctx) or is_array(ctx)


BLOCK = Block("backup", "Backup", steps, enabled)
