"""Block health: SMART (pool, array and system disks), scrubs, snapshot jobs, spindown, weekly system
image, mail (specs/rebuild/blocks/6-vms-health-dashboard.md). Everything through OMV RPC."""

import math
from collections.abc import Iterator

from omve.blocks.base import warn_once
from omve.engine.step import Block, Change, Ctx, Step
from omve.errors import OmveError
from omve.redact import add_secret
from omve.system.omv import NEW_UUID

HD_IDLE = "/etc/default/hd-idle"
UNITS = ("hourly", "daily", "weekly", "monthly")


# --- disks -------------------------------------------------------------------------------------
def profile_disks(ctx: Ctx) -> list[str]:
    """by-id names of every pool and array disk, profile order, once each."""
    st = ctx.profile.storage
    out = [d for v in st.fast.vdevs for d in v.disks]
    h = st.hdd
    if h is not None:
        out += [d for v in h.vdevs for d in v.disks] if h.type == "zfs" else [*h.data, *h.parity]
    return list(dict.fromkeys(out))


def smart_disks(ctx: Ctx) -> list[tuple[str, str]]:
    """(label, device file) of the profile's disks present + the system disk."""
    out = []
    for d in profile_disks(ctx):
        dev = ctx.sys.disks.by_id(d)
        if dev:
            out.append((d, dev))
    sysdev = ctx.sys.disks.system_disk()
    if sysdev not in {dev for _, dev in out}:
        out.append(("system", sysdev))
    return out


def hdd_disks(ctx: Ctx) -> list[tuple[str, str]]:
    """(by-id, device) of the rotational disks of the hdd tier."""
    h = ctx.profile.storage.hdd
    if h is None:
        return []
    ids = [d for v in h.vdevs for d in v.disks] if h.type == "zfs" else [*h.data, *h.parity]
    out = []
    for d in ids:
        dev = ctx.sys.disks.by_id(d)
        if dev and ctx.sys.disks.rotational(dev):
            out.append((d, dev))
    return out


# --- 1-3: SMART --------------------------------------------------------------------------------
def _smart_check(ctx: Ctx) -> Change | None:
    """Monitoring on, every 30 min, never waking a sleeping disk."""
    s = ctx.sys.omv.call("Smart", "getSettings")
    if s.get("enable") and s.get("powermode") == "standby" and int(s.get("interval", 0)) == 1800:
        return None
    return Change("SMART monitoring on (every 30 min, sleeping disks left asleep)")


def _smart_apply(ctx: Ctx) -> None:
    """Smart.setSettings (temperatures kept)."""
    s = ctx.sys.omv.call("Smart", "getSettings")
    ctx.sys.omv.call(
        "Smart",
        "setSettings",
        {
            "enable": True,
            "interval": 1800,
            "powermode": "standby",
            "tempdiff": int(s.get("tempdiff", 0)),
            "tempmax": int(s.get("tempmax", 0)),
        },
    )


def _devices(ctx: Ctx) -> list[dict]:
    """OMV's SMART device entries."""
    return ctx.sys.omv.confdb_read("conf.service.smartmontools.device") or []


def smart_disk_step(label: str, dev: str) -> Step:
    """SMART monitoring of one disk."""

    def check(ctx: Ctx) -> Change | None:
        """Its device file is listed and enabled."""
        r = ctx.sys.disks.resolve
        if any(r(d.get("devicefile", "")) == dev and d.get("enable") for d in _devices(ctx)):
            return None
        if ctx.state.is_done(f"smart-skip:{dev}"):
            return None
        return Change(f"SMART on {label} ({dev})")

    def apply(ctx: Ctx) -> None:
        """Smart.setDeviceSettings (virtual disks refuse it: warning, step done)."""
        cur = next((d for d in _devices(ctx) if ctx.sys.disks.resolve(d.get("devicefile", "")) == dev), None)
        try:
            ctx.sys.omv.call(
                "Smart",
                "setDeviceSettings",
                {"uuid": cur["uuid"] if cur else NEW_UUID, "devicefile": dev, "enable": True},
            )
        except OmveError as exc:
            ctx.ui.warn(f"SMART not available on {label} ({dev}): {exc.message}")
            ctx.state.mark_done(f"smart-skip:{dev}")

    return Step(f"health.smart-disk:{label}", f"SMART on {label}", check, apply)


def _jobs(ctx: Ctx) -> list[dict]:
    """OMV's scheduled SMART tests."""
    return ctx.sys.omv.confdb_read("conf.service.smartmontools.job") or []


def smart_tests_step(label: str, dev: str) -> Step:
    """Short test every Sunday 03:00, long test the 1st of the month 04:00."""
    tests = {
        "S": {"hour": "03", "dayofmonth": "*", "dayofweek": "7"},
        "L": {"hour": "04", "dayofmonth": "01", "dayofweek": "*"},
    }

    def missing(ctx: Ctx) -> list[str]:
        """Test types without their job."""
        have = {j.get("comment") for j in _jobs(ctx)}
        return [t for t in tests if f"OMVE {t} {label}" not in have]

    def check(ctx: Ctx) -> Change | None:
        """Both jobs exist (skipped disks: none wanted)."""
        if ctx.state.is_done(f"smart-skip:{dev}"):
            return None
        m = missing(ctx)
        return (
            Change(
                f"SMART tests on {label}: "
                + ", ".join({"S": "short weekly", "L": "long monthly"}[t] for t in m)
            )
            if m
            else None
        )

    def apply(ctx: Ctx) -> None:
        """Smart.setScheduledTest per missing type."""
        for t in missing(ctx):
            ctx.sys.omv.call(
                "Smart",
                "setScheduledTest",
                {
                    "uuid": NEW_UUID,
                    "enable": True,
                    "devicefile": dev,
                    "type": t,
                    "comment": f"OMVE {t} {label}",
                    "month": "*",
                    **tests[t],
                },
            )

    return Step(f"health.smart-tests:{label}", f"SMART tests on {label}", check, apply)


# --- 4-5: scrubs, snapshots --------------------------------------------------------------------
def pools(ctx: Ctx) -> list[str]:
    """ZFS pools of the profile."""
    st = ctx.profile.storage
    return [st.fast.pool] + ([st.hdd.name] if st.hdd is not None and st.hdd.type == "zfs" else [])


def scrub_step(pool: str) -> Step:
    """Monthly scrub (OMV's own "*" job counts)."""
    cron = {"minute": ["0"], "hour": ["2"], "dayofmonth": ["1"], "month": ["*"], "dayofweek": ["*"]}

    def check(ctx: Ctx) -> Change | None:
        """A scrub job for the pool or all pools."""
        jobs = ctx.sys.omv.confdb_read("conf.service.zfs.scrubjob") or []
        return None if any(j.get("pool") in (pool, "*") for j in jobs) else Change(f"monthly scrub of {pool}")

    def apply(ctx: Ctx) -> None:
        """Zfs.setScrubJob."""
        ctx.sys.omv.call(
            "Zfs",
            "setScrubJob",
            {
                "uuid": NEW_UUID,
                "enable": True,
                "pool": pool,
                "execution": "monthly",
                **cron,
                "everynminute": False,
                "everynhour": False,
                "everyndayofmonth": False,
                "sendemail": True,
                "emailonerror": True,
                "comment": f"OMVE scrub {pool}",
            },
        )

    return Step(f"health.scrub:{pool}", f"scrub of {pool}", check, apply)


def snapshot_plan(ctx: Ctx) -> list[tuple[str, str, int, bool]]:
    """(dataset, unit, count, recursive) for every folder and app with snapshots."""
    st = ctx.profile.storage
    out: list[tuple[str, str, int, bool]] = []

    def add(ds: str, snaps, recursive: bool) -> None:
        """One job per unit with a count."""
        for u in UNITS:
            n = getattr(snaps, u) if snaps else 0
            if n:
                out.append((ds, u, n, recursive))

    for f in st.folders:
        if f.on == "fast":
            add(f"{st.fast.pool}/{f.path}", f.snapshots, False)
        elif st.hdd is not None and st.hdd.type == "zfs":
            add(f"{st.hdd.name}/{f.path}", f.snapshots, False)
    for app in ctx.profile.apps:
        ds = f"{st.fast.pool}/apps/{app.name}"
        children = [x for x in app.folders if x.dataset]
        # Recursive (files and databases at the same instant) unless a child wants other snapshots.
        together = all(x.snapshots is None for x in children)
        add(ds, app.snapshots, together)
        if not together:
            for x in children:
                add(f"{ds}/{x.path}", app.snapshots if x.snapshots is None else x.snapshots, False)
    return out


def _snap_jobs(ctx: Ctx) -> list[dict]:
    """OMV's snapshot jobs."""
    return ctx.sys.omv.confdb_read("conf.service.zfs.snapshotjob") or []


def snapshots_step(ds: str, unit: str, n: int, recursive: bool) -> Step:
    """One snapshot job (comment `OMVE <unit> <dataset>`)."""
    comment = f"OMVE {unit} {ds}"

    def job(ctx: Ctx) -> dict | None:
        """The existing job."""
        return next((j for j in _snap_jobs(ctx) if j.get("comment") == comment), None)

    def check(ctx: Ctx) -> Change | None:
        """Retention and recursion as wanted."""
        j = job(ctx)
        if (
            j
            and int(j.get("retention", -1)) == n
            and bool(j.get("recursive")) == recursive
            and j.get("enable")
        ):
            return None
        return Change(f"{unit} snapshots of {ds}: keep {n}" + (" (with its children)" if recursive else ""))

    def apply(ctx: Ctx) -> None:
        """Zfs.setSnapshotJob."""
        j = job(ctx)
        ctx.sys.omv.call(
            "Zfs",
            "setSnapshotJob",
            {
                "uuid": j["uuid"] if j else NEW_UUID,
                "enable": True,
                "dataset": ds,
                "prefix": f"omve-{unit}",
                "retention": n,
                "retentionunit": "count",
                "recursive": recursive,
                "execution": unit,
                "minute": ["0"],
                "hour": ["3"],
                "dayofmonth": ["*"],
                "month": ["*"],
                "dayofweek": ["*"],
                "everynminute": False,
                "everynhour": False,
                "everyndayofmonth": False,
                "sendemail": False,
                "emailonerror": True,
                "comment": comment,
            },
        )

    return Step(f"health.snapshots:{ds}:{unit}", f"{unit} snapshots of {ds}", check, apply)


# --- 6: spindown -------------------------------------------------------------------------------
def spindown_code(minutes: int) -> int:
    """hdparm -S code: ≤ 20 min → m*12 (5 s units); else 240 + ceil(m/30) (30 min units, max 251)."""
    if minutes <= 20:
        return minutes * 12
    return min(251, 240 + math.ceil(minutes / 30))


def _hdparm(ctx: Ctx) -> list[dict]:
    """OMV's hdparm entries."""
    return ctx.sys.omv.confdb_read("conf.system.hdparm") or []


def apm_step(byid: str, dev: str, minutes: int) -> Step:
    """APM disk: OMV's hdparm entry (apm 127 allows spindown)."""
    code = spindown_code(minutes)

    def entry(ctx: Ctx) -> dict | None:
        """Its entry."""
        return next(
            (e for e in _hdparm(ctx) if e.get("devicefile") in (dev, f"/dev/disk/by-id/{byid}")), None
        )

    def check(ctx: Ctx) -> Change | None:
        """apm 127, spindown code, write cache."""
        e = entry(ctx)
        if (
            e
            and int(e.get("apm", 0)) == 127
            and int(e.get("spindowntime", -1)) == code
            and e.get("writecache")
        ):
            return None
        return Change(f"{byid} sleeps after {minutes} min (hdparm)")

    def apply(ctx: Ctx) -> None:
        """DiskMgmt.setHdParm; the apply step and smartctl-hdparm make it live."""
        e = entry(ctx)
        ctx.sys.omv.call(
            "DiskMgmt",
            "setHdParm",
            {
                "uuid": e["uuid"] if e else NEW_UUID,
                "devicefile": dev,
                "apm": 127,
                "aam": 0,
                "spindowntime": code,
                "writecache": True,
            },
        )
        ctx.state.put("hdparm_restart", True)

    return Step(f"health.spindown:{byid}", f"{byid} spindown", check, apply)


def hd_idle_text(ctx: Ctx, disks: list[str]) -> str:
    """/etc/default/hd-idle for the disks without APM (empty list: hd-idle off)."""
    if not disks:
        return "# Managed by OMVE: no disk needs hd-idle.\nSTART_HD_IDLE=false\n"
    secs = ctx.profile.storage.hdd.spindown_minutes * 60  # type: ignore[union-attr]
    opts = "-i 0 " + " ".join(f"-a /dev/disk/by-id/{d} -i {secs}" for d in disks)
    return f'# Managed by OMVE\nSTART_HD_IDLE=true\nHD_IDLE_OPTS="{opts}"\n'


def hd_idle_step(disks: list[str]) -> Step:
    """hd-idle for disks without APM (WD40EFAX…); off and not failing at boot when unused."""

    def check(ctx: Ctx) -> Change | None:
        """File as wanted; service on (disks) or disabled (none)."""
        if not ctx.sys.apt.installed("hd-idle"):
            return None
        f_ok = ctx.sys.files.read_text(HD_IDLE) == hd_idle_text(ctx, disks)
        sd = ctx.sys.systemd
        on = sd.is_enabled("hd-idle.service")
        if f_ok and (on and sd.is_active("hd-idle.service") if disks else not on):
            return None
        return Change(f"hd-idle for {', '.join(disks)}" if disks else "hd-idle off (no disk needs it)")

    def apply(ctx: Ctx) -> None:
        """Write, enable + restart, or disable."""
        ctx.sys.files.write_if_changed(HD_IDLE, hd_idle_text(ctx, disks))
        sd = ctx.sys.systemd
        if disks:
            sd.enable_now("hd-idle.service")
            sd.restart("hd-idle.service")
        else:
            sd.disable_now("hd-idle.service")
            sd.reset_failed("hd-idle.service")

    return Step("health.hd-idle", "hd-idle", check, apply, idle=False)


def spindown_steps(ctx: Ctx) -> Iterator[Step]:
    """hdparm for APM disks, hd-idle for the rest (spindown_minutes 0: never)."""
    h = ctx.profile.storage.hdd
    minutes = h.spindown_minutes if h is not None else 0
    no_apm = []
    if minutes:
        for byid, dev in hdd_disks(ctx):
            if ctx.sys.disks.has_apm(dev):
                yield apm_step(byid, dev, minutes)
            else:
                no_apm.append(byid)
    yield hd_idle_step(no_apm)


# --- 8-9: apply, mail ----------------------------------------------------------------------------
def _apply_check(ctx: Ctx) -> Change | None:
    """Nothing pending."""
    return Change("apply OMV's pending changes") if ctx.sys.omv.is_dirty() else None


def _apply_apply(ctx: Ctx) -> None:
    """apply_changes; hdparm settings live now."""
    ctx.sys.omv.apply_changes()
    if ctx.state.get("hdparm_restart"):
        ctx.sys.systemd.start("smartctl-hdparm.service")
        ctx.state.put("hdparm_restart", False)


def mail_wanted(ctx: Ctx) -> dict | None:
    """EmailNotification settings from `mail:` (Gmail app passwords without their spaces)."""
    m = ctx.profile.server.mail
    if m is None:
        return None
    user = m.user or m.to
    password = ctx.profile.secrets["MAIL_PASSWORD"].replace(" ", "")
    add_secret(password)  # the form OMV stores (and returns) is masked in the log too
    return {
        "enable": True,
        "server": m.server,
        "port": m.port,
        "tls": m.tls,
        "sender": user,
        "authenable": True,
        "username": user,
        "password": password,
        "primaryemail": m.to,
        "secondaryemail": m.cc,
    }


def _mail_check(ctx: Ctx) -> Change | None:
    """Settings equal (no mail: only a warning when notifications are off)."""
    cur = ctx.sys.omv.call("EmailNotification", "get", secret=True)  # the answer has the password
    want = mail_wanted(ctx)
    if want is None:
        if not cur.get("enable"):
            warn_once(ctx, "no `mail:` in server.yaml: alerts and reports are not e-mailed")
        return None
    if all(cur.get(k) == v for k, v in want.items()):
        return None
    return Change(f"e-mail alerts to {want['primaryemail']} via {want['server']}")


def _mail_apply(ctx: Ctx) -> None:
    """Set, apply, send a test mail, then look at the queue."""
    o = ctx.sys.omv
    o.call("EmailNotification", "set", mail_wanted(ctx), secret=True)
    o.apply_changes()
    o.call("EmailNotification", "sendTestEmail")
    ctx.sys.host.sleep(15)
    if not ctx.sys.host.mail_queue_empty():
        ctx.ui.warn("the test e-mail is still queued: check the mail settings (postqueue -p)")


def steps(ctx: Ctx) -> Iterator[Step]:
    """SMART, scrubs, snapshots, spindown, apply, mail."""
    yield Step("health.smart", "SMART monitoring", _smart_check, _smart_apply)
    disks = smart_disks(ctx)
    for label, dev in disks:
        yield smart_disk_step(label, dev)
    for label, dev in disks:
        yield smart_tests_step(label, dev)
    for p in pools(ctx):
        yield scrub_step(p)
    for ds, unit, n, rec in snapshot_plan(ctx):
        yield snapshots_step(ds, unit, n, rec)
    yield from spindown_steps(ctx)
    from omve.blocks import sysimage

    yield from sysimage.steps(ctx)
    yield Step("health.apply", "OMV changes applied", _apply_check, _apply_apply)
    yield Step("health.mail", "e-mail alerts", _mail_check, _mail_apply)


BLOCK = Block("health", "Health", steps)
