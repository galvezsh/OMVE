"""`omve nightly run|status`: database dumps → ZFS snapshot → Borg (private mount tree) → prune →
SnapRAID diff/sync → scrub → status → monthly check. Port of 0.18 sbin/omve-nightly: the JSON keys of
/var/lib/omve/nightly.json are read by SpyTower and the banner (blocks/7-backup-nightly.md)."""

import fcntl
import json
import re
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from omve import storage_map
from omve.system import borg as borg_mod
from omve.system import nightly_ops
from omve.system.borg import PASS_FILE

CONF = "/etc/omve/nightly.json"
STATUS = "/var/lib/omve/nightly.json"
PARITY_PUBLIC = "/var/lib/omve/parity-state.json"
REBUILD = "/etc/omve/array-rebuild.json"  # written by the array steps while a disk is being replaced
LOCK = "/run/omve-nightly.lock"


class Nightly:
    """One run: config, result file and the machine operations (replaceable in tests)."""

    def __init__(
        self,
        ops: ModuleType = nightly_ops,
        borg: ModuleType = borg_mod,
        conf_path: str = CONF,
        status_path: str = STATUS,
    ) -> None:
        """Load the config and the last result."""
        self.ops, self.borg = ops, borg
        self.conf = ops.read_json(conf_path)
        self.status_path = status_path
        self.status = ops.read_json(status_path)

    # --- the result file -----------------------------------------------------------------------
    def put(self, section: str | None, **values: Any) -> None:
        """Merge values into the result (top level or one section) and write it (0600)."""
        target = self.status if section is None else self.status.setdefault(section, {})
        target.update(values)
        self.ops.write_json(self.status_path, self.status, 0o600)

    def b(self, key: str) -> Any:
        """A backup setting."""
        return self.conf["backup"][key]

    def p(self, key: str) -> Any:
        """A parity setting."""
        return self.conf["parity"][key]

    # --- steps ---------------------------------------------------------------------------------
    def dumps(self) -> None:
        """Dump every labelled database container into <dumps>/<name>.sql|.sqlite."""
        o = self.ops
        d = self.b("dumps")
        o.ensure_dir(self.b("cache"))
        o.ensure_dir(d)
        res: list[dict] = []
        if not o.docker_active():
            self.put("backup", dumps=res)
            return
        for name, kind in o.db_containers(True):
            err = self.dump_one(name, kind, d)
            o.say(f"Dump of {name} ({kind}): " + ("ok" if err is None else f"FAILED: {err}"))
            res.append({"name": name, "type": kind, "ok": err is None, "error": err or ""})
        seen = {r["name"] for r in res}
        for name, _ in o.db_containers(False):
            if name not in seen:
                o.say(f"Dump of {name}: FAILED: the container is not running")
                res.append({"name": name, "type": "", "ok": False, "error": "stopped"})
        self.put("backup", dumps=res)

    def dump_one(self, c: str, kind: str, d: str) -> str | None:
        """One dump; None when ok, else the error."""
        o = self.ops
        if kind == "postgres":
            out, err = (
                f"{d}/{c}.sql",
                o.exec_dump(c, 'exec pg_dumpall -U "${POSTGRES_USER:-postgres}"', f"{d}/{c}.sql.part"),
            )
        elif kind in ("mariadb", "mysql"):
            script = (
                'export MYSQL_PWD="${MARIADB_ROOT_PASSWORD:-${MYSQL_ROOT_PASSWORD:-}}"; '
                "d=mariadb-dump; command -v $d >/dev/null 2>&1 || d=mysqldump; "
                "exec $d -uroot --all-databases --single-transaction --routines --events"
            )
            out, err = f"{d}/{c}.sql", o.exec_dump(c, script, f"{d}/{c}.sql.part")
        elif kind.startswith("sqlite:/"):
            out = f"{d}/{c}.sqlite"
            src = o.host_path(c, kind.removeprefix("sqlite:"))
            err = (
                o.sqlite_copy(src, out + ".part")
                if src and Path(src).is_file()
                else f"{kind.removeprefix('sqlite:')} not found outside the container"
            )
        else:
            return f"unknown type: {kind} (postgres, mariadb or sqlite:/path)"
        if err is None and o.finish_dump(out + ".part", out):
            return None
        o.remove(out + ".part")
        return err or "empty dump"

    def backup(self) -> None:
        """Snapshot, Borg create in a private mount tree, drop the snapshot; then prune + compact."""
        o, repo, cache = self.ops, self.b("repo"), self.b("cache")
        archive = "omve-" + time.strftime("%Y-%m-%dT%H:%M:%S")
        err = ""
        for pool in self.b("pools"):
            if not o.snapshot(pool):
                err = f"could not snapshot {pool}"
        if err:
            rc, out = 2, ""
        else:
            r = o.create_in_namespace(launcher(), archive)
            rc, out = r.rc, r.out + r.err
        for pool in self.b("pools"):
            o.destroy(pool)
        if borg_ok(rc):
            m = re.search(r"(?ms)^\{.*^\}", out)
            info: dict = {}
            if m:
                try:
                    st = json.loads(m.group(0))["archive"]["stats"]
                    info = {"size": st.get("original_size"), "files": st.get("nfiles")}
                except (ValueError, KeyError):
                    info = {}
            warn = (
                ""
                if rc == 0
                else o.short("\n".join(ln for ln in out.splitlines() if not ln.startswith(("{", "}", " "))))
            )
            self.put(
                "backup",
                result="ok" if rc == 0 else "warning",
                error="",
                last_ok=o.now(),
                archive=archive,
                last=info,
                warning=warn,
            )
            o.say(f"Backup {archive}: ok" + ("" if rc == 0 else " (with warnings)"))
        else:
            err = err or o.short(
                "\n".join(ln for ln in out.splitlines() if not ln.startswith(("{", "}", " ", '"')))
            )
            self.put("backup", result="failed", error=err)
            o.say(f"Backup: FAILED: {err}")
        k = self.b("keep")
        r = self.borg.run(
            "prune",
            "--glob-archives",
            "omve-*",
            "--keep-daily",
            str(k["daily"]),
            "--keep-weekly",
            str(k["weekly"]),
            "--keep-monthly",
            str(k["monthly"]),
            repo,
            cache=cache,
        )
        if borg_ok(r.rc):
            r = self.borg.run("compact", repo, cache=cache)
        if not borg_ok(r.rc):
            if self.status.get("backup", {}).get("result") != "failed":  # keep the first error
                self.put("backup", result="failed", error="prune: " + o.short(r.out + r.err))
            o.say(f"Pruning old backups: FAILED: {o.short(r.out + r.err)}")
        size = self.borg.repo_size(repo, cache=cache)
        self.put(
            "backup", archives=self.borg.archives(repo, cache=cache), **({"repo_size": size} if size else {})
        )

    def check(self) -> None:
        """borg check on check_day (or OMVE_NIGHTLY_CHECK=1)."""
        day = self.b("check_day")
        if not ((day and self.ops.today()[0] == day) or _env("OMVE_NIGHTLY_CHECK")):
            return
        r = self.borg.run("check", self.b("repo"), cache=self.b("cache"))
        ok = borg_ok(r.rc)
        self.put(
            "backup",
            check={
                "last": self.ops.now(),
                "result": "ok" if ok else "failed",
                "error": "" if ok else self.ops.short(r.out + r.err),
            },
        )
        self.ops.say("Backup check: " + ("ok" if ok else f"FAILED: {self.ops.short(r.out + r.err)}"))

    def parity(self) -> None:
        """snapraid diff; hold the sync when too many files were deleted; else sync."""
        o, cf = self.ops, self.p("conf")
        if o.read_json(REBUILD):
            self.put("parity", result="failed", error="a replaced disk is not rebuilt", last_run=o.now())
            o.say("Parity: NOT synced: a replaced disk is not rebuilt yet (sudo omve apply)")
            return
        r = o.snapraid(cf, "diff")
        out = r.out + r.err
        if r.rc == 1:
            self.put("parity", result="failed", error="diff: " + o.short(out), last_run=o.now())
            o.say(f"Parity: FAILED to diff: {o.short(out)}")
            return
        ignore = self.p("ignore")
        removed = len(
            [
                ln
                for ln in out.splitlines()
                if ln.startswith("remove ") and not (ignore and ln.startswith(f"remove {ignore}"))
            ]
        )
        changes = {
            m.group(2): int(m.group(1))
            for m in re.finditer(r"(?m)^\s*(\d+)\s+(added|removed|updated|moved|copied)\s*$", out)
        }
        self.put("parity", changes=changes, removed=removed, last_run=o.now())
        limit = self.p("delete_threshold")
        if removed > limit:
            self.put("parity", result="held", error="")
            o.say(f"Parity: NOT synced: {removed} files deleted (limit {limit})")
            o.mail_root(
                o.text("mail_parity_held"),
                o.text("mail_parity_held_body", n=str(removed), max=str(limit), name=self.p("name")),
            )
            return
        r = o.snapraid(cf, "sync")
        if r.rc == 0:
            self.put("parity", result="ok", error="", last_sync=o.now())
            o.say(f"Parity synced ({removed} deleted, limit {limit})")
        else:
            self.put("parity", result="failed", error="sync: " + o.short(r.out + r.err))
            o.say(f"Parity: FAILED to sync: {o.short(r.out + r.err)}")

    def scrub(self) -> None:
        """Scrub part of the array on its weekday, then record the array's status."""
        o, cf, s = self.ops, self.p("conf"), self.p("scrub")
        if o.read_json(REBUILD):
            return  # nothing to check until the replaced disk is rebuilt
        if s["percent"] > 0 and (o.today()[1] == s["weekday"] or _env("OMVE_NIGHTLY_SCRUB")):
            r = o.snapraid(cf, "scrub", "-p", str(s["percent"]), "-o", str(s["older_days"]))
            ok = r.rc == 0
            self.put(
                "parity",
                scrub={
                    "last": o.now(),
                    "result": "ok" if ok else "failed",
                    "error": "" if ok else o.short(r.out + r.err),
                },
            )
            o.say(
                f"Parity scrub ({s['percent']} %): " + ("ok" if ok else f"FAILED: {o.short(r.out + r.err)}")
            )
        out = (lambda r: r.out + r.err)(o.snapraid(cf, "status"))
        if re.search(r"No error detected|The array is empty", out):
            self.put("parity", errors=0)
        else:
            m = re.search(r"(\d+) errors?", out)
            bad = " ".join(ln for ln in out.splitlines() if re.search(r"(?i)error|danger", ln))[:300]
            self.put("parity", errors=int(m.group(1)) if m else 1, status=bad)

    def parity_public(self) -> None:
        """Public subset for the login banner (0644)."""
        p = self.status.get("parity", {})
        self.ops.write_json(
            PARITY_PUBLIC, {"result": p.get("result", ""), "last_sync": p.get("last_sync", 0)}, 0o644
        )

    # --- the whole run -------------------------------------------------------------------------
    def run(self) -> int:
        """Every step; a failed step does not stop the independent ones; running=false at the end."""
        o = self.ops
        if not self.conf:
            o.say(f"No {CONF}: nothing to do")
            return 0
        backup_on = bool(self.conf.get("backup", {}).get("enabled"))
        parity_on = bool(self.conf.get("parity", {}).get("enabled"))
        self.put(None, running=True, started=o.now())
        self.put("backup", enabled=backup_on)
        self.put("parity", enabled=parity_on)

        def dumps_failed(e: str) -> None:
            self.put("backup", dumps=[{"name": "dumps", "type": "", "ok": False, "error": e}])

        steps = []
        if backup_on:
            steps += [
                ("dumps", self.dumps, dumps_failed),
                ("backup", self.backup, lambda e: self.put("backup", result="failed", error=e)),
            ]
        if parity_on:
            steps += [
                ("parity", self.parity, lambda e: self.put("parity", result="failed", error=e)),
                (
                    "scrub",
                    self.scrub,
                    lambda e: self.put("parity", scrub={"last": o.now(), "result": "failed", "error": e}),
                ),
                ("parity state", self.parity_public, lambda e: None),
            ]
        if backup_on:
            steps.append(
                (
                    "check",
                    self.check,
                    lambda e: self.put("backup", check={"last": o.now(), "result": "failed", "error": e}),
                )
            )
        steps.append(("map", self.map, lambda e: self.put("map", result="failed", error=e)))
        try:
            for name, step, failed in steps:
                try:
                    step()
                except Exception as exc:  # one broken step never stops the next ones (AGENTS.md)
                    msg = o.short(f"{type(exc).__name__}: {exc}")
                    o.say(f"{name}: FAILED: {msg}")
                    failed(msg)
        finally:
            self.put(None, running=False, finished=o.now())
        return 0

    def map(self) -> None:
        """Last step: verify the storage map, write the result (by nightly); a wrong place = a
        warning (SpyTower shows it red, omve-alert mails it)."""
        o = self.ops
        doc = o.read_json(storage_map.EXPECTED)
        if not doc:
            self.put("map", result="none", last=o.now(), wrong=[])
            return
        rows = storage_map.verify(doc, o.place_of, o.system_disk())
        o.write_json(storage_map.RESULT, storage_map.result(rows, o.now(), "nightly"), 0o600)
        wrong = storage_map.wrong_lines(rows)
        for line in wrong:
            o.say(f"WARNING: storage map: {line}")
        self.put("map", result="warning" if wrong else "ok", last=o.now(), wrong=wrong)

    def create(self, archive: str) -> int:
        """Inside the private namespace: tmpfs tree, snapshots and the system state (/etc/omve,
        /var/lib/omve, /etc/openmediavault) mounted read-only, borg create."""
        o = self.ops
        o.mount_tree()
        skip = self.b("skip")
        missed = False
        for pool in self.b("pools"):
            for ds in o.datasets(pool):
                if any(ds == s or ds.startswith(s + "/") for s in skip):
                    continue
                if not o.mount_snapshot(ds):
                    o.say(f"WARNING: could not mount {ds}@{o.SNAP}: not backed up")
                    missed = True
        system = list(self.conf["backup"].get("system") or [])
        for path in system:
            if not o.mount_system_path(path):
                o.say(f"WARNING: could not mount {path}: not backed up")
                missed = True
        args = [
            "create",
            "--json",
            "--compression",
            "zstd,3",
            "--exclude-caches",
            "--exclude",
            "sh:**/snapraid.content",
            "--exclude",
            "sh:**/snapraid.content.tmp",
        ]
        for e in self.b("exclude"):
            args += ["--exclude", f"pp:{e}"]
        paths = list(self.b("pools"))
        if system:  # the passphrase never goes inside the repository it opens
            args += ["--exclude", f"pp:system{PASS_FILE}"]
            paths.append("system")
        r = self.borg.run(*args, f"{self.b('repo')}::{archive}", *paths, cache=self.b("cache"), cwd=o.TREE)
        sys.stdout.write(r.out)
        sys.stderr.write(r.err)
        return 1 if missed and r.rc == 0 else r.rc  # a dataset left out = a warning


def borg_ok(rc: int) -> bool:
    """Borg finished its work: 0, or a warning (1 legacy, 100-127 with BORG_EXIT_CODES=modern).
    128+ means killed by a signal: a failure."""
    return rc in (0, 1) or 100 <= rc <= 127


def _env(name: str) -> bool:
    """A test switch from the environment (=1)."""
    import os

    return os.environ.get(name) == "1"


def launcher() -> list[str]:
    """How to start this omve again (for the namespaced child)."""
    root = Path(__file__).resolve().parents[2]
    return [sys.executable, "-I", str(root / "src" / "omve" / "__main__.py")]


def main(action: str, archive: str | None = None) -> int:
    """omve nightly run | status | _create ARCHIVE."""
    if action == "status":
        print(json.dumps(nightly_ops.read_json(STATUS), indent=2, sort_keys=True))
        return 0
    n = Nightly()
    if action == "_create" and archive:
        return n.create(archive)
    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            nightly_ops.say("A nightly job is already running")
            return 0
        return n.run()
