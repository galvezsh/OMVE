"""nightly.py with fake operations (blocks/7-backup-nightly.md, AC21)."""

import unittest
from types import SimpleNamespace

from omve import nightly
from omve.system.proc import Result

CONF = {
    "backup": {
        "enabled": True,
        "repo": "/b/borg",
        "pools": ["flash"],
        "skip": ["flash/vms"],
        "exclude": [],
        "keep": {"daily": 7, "weekly": 4, "monthly": 6},
        "check_day": 1,
        "dumps": "/mnt/flash/omve/dumps",
        "cache": "/var/cache/omve/borg",
        "system": ["/etc/omve", "/var/lib/omve", "/etc/openmediavault"],
    },
    "parity": {
        "enabled": True,
        "name": "bulk",
        "conf": "/etc/snapraid/bulk.conf",
        "delete_threshold": 50,
        "scrub": {"percent": 12, "older_days": 10, "weekday": "sun"},
        "ignore": "backups/",
    },
}
DIFF = "remove backups/borg/data/1\nremove media/a.mkv\n       3 added\n       1 removed\n"


class FakeOps:
    """nightly_ops in memory."""

    SNAP = "omve-nightly"
    TREE = "/run/omve-nightly"

    def __init__(self, diff: str = DIFF, day: int = 1, weekday: str = "sun") -> None:
        """Containers, snapraid answers, the written files."""
        self.files: dict[str, dict] = {"conf": CONF}
        self.log: list[str] = []
        self.mails: list[str] = []
        self.diff, self.day, self.weekday = diff, day, weekday
        self.containers = [("nextcloud-db", "postgres")]
        self.all_containers = [("nextcloud-db", "postgres"), ("old-db", "mariadb")]

    def read_json(self, path: str) -> dict:
        """Config or status."""
        return dict(self.files.get("conf" if path == nightly.CONF else path, {}))

    def write_json(self, path: str, data: dict, mode: int) -> None:
        """Keep a copy."""
        import copy

        self.files[path] = copy.deepcopy(data)

    def now(self) -> int:
        """Fixed time."""
        return 1000

    def today(self) -> tuple[int, str]:
        """Fixed day."""
        return self.day, self.weekday

    def short(self, text: str) -> str:
        """Same as the real one."""
        return " ".join(text.split())[:300]

    def say(self, line: str) -> None:
        """Record."""
        self.log.append(line)

    def snapraid(self, conf: str, *args: str) -> Result:
        """diff / sync / scrub / status."""
        self.log.append("snapraid " + " ".join(args))
        out = {"diff": self.diff, "status": "No error detected"}.get(args[0], "")
        return Result(("snapraid",), 2 if args[0] == "diff" else 0, out, "")

    def create_in_namespace(self, launcher: list[str], archive: str) -> Result:
        """borg create output."""
        self.log.append(f"create {archive}")
        return Result(("x",), 0, '{\n "archive": {"stats": {"original_size": 10, "nfiles": 2}}\n}\n', "")

    def __getattr__(self, name: str):
        """Every other operation: recorded, succeeds."""
        answers = {"docker_active": True, "snapshot": True, "exec_dump": None, "finish_dump": True}

        def op(*args, **kw):
            """Record the call."""
            if name == "db_containers":
                return self.containers if args[0] else self.all_containers
            if name == "mail_root":
                self.mails.append(args[0])
            if name == "text":
                return args[0]
            self.log.append(f"{name} {' '.join(map(str, args))}")
            return answers.get(name)

        return op


def fake_borg() -> SimpleNamespace:
    """borg.run always ok."""
    calls: list[str] = []
    return SimpleNamespace(
        calls=calls,
        run=lambda *a, **kw: calls.append(" ".join(a)) or Result(("borg",), 0, "", ""),
        archives=lambda r, cache=None: 3,
        repo_size=lambda r, cache=None: 1234,
    )


class NightlyTest(unittest.TestCase):
    """A whole run."""

    def run_once(self, ops: FakeOps) -> tuple[dict, SimpleNamespace]:
        """Run and return the status and borg."""
        borg = fake_borg()
        n = nightly.Nightly(ops=ops, borg=borg, conf_path=nightly.CONF, status_path="/status")  # type: ignore[arg-type]
        self.assertEqual(n.run(), 0)
        return ops.files["/status"], borg

    def test_full_run(self) -> None:
        """Dumps, backup, prune, parity sync (deletions in backups/ ignored), check; running false."""
        ops = FakeOps()
        st, borg = self.run_once(ops)
        self.assertFalse(st["running"])
        dumps = {d["name"]: d for d in st["backup"]["dumps"]}
        self.assertTrue(dumps["nextcloud-db"]["ok"])
        self.assertEqual(dumps["old-db"]["error"], "stopped")
        self.assertEqual(st["backup"]["result"], "ok")
        self.assertEqual(st["backup"]["last"], {"size": 10, "files": 2})
        self.assertTrue(st["backup"]["archive"].startswith("omve-"))
        self.assertEqual((st["backup"]["archives"], st["backup"]["repo_size"]), (3, 1234))
        self.assertTrue(any(c.startswith("prune --glob-archives omve-* --keep-daily 7") for c in borg.calls))
        self.assertEqual(st["parity"]["removed"], 1)
        self.assertEqual(st["parity"]["changes"], {"added": 3, "removed": 1})
        self.assertEqual(st["parity"]["result"], "ok")
        self.assertIn("snapraid scrub -p 12 -o 10", ops.log)
        self.assertEqual(st["backup"]["check"]["result"], "ok")
        self.assertEqual(ops.files[nightly.PARITY_PUBLIC], {"result": "ok", "last_sync": 1000})
        self.assertIn("destroy flash", ops.log)

    def test_too_many_deletions_hold_the_sync(self) -> None:
        """More deletions than the limit: no sync, result held, mail to root."""
        diff = "".join(f"remove media/{i}\n" for i in range(60))
        ops = FakeOps(diff=diff, day=2, weekday="mon")
        st, _ = self.run_once(ops)
        self.assertEqual(st["parity"]["result"], "held")
        self.assertNotIn("snapraid sync", ops.log)
        self.assertEqual(ops.mails, ["mail_parity_held"])
        self.assertNotIn("check", st["backup"])  # not check day
        self.assertFalse([x for x in ops.log if x.startswith("snapraid scrub")])  # not the scrub weekday

    def test_replaced_disk_waits_for_its_files(self) -> None:
        """While a replaced disk is not rebuilt the parity is not touched (it holds those files)."""
        ops = FakeOps()
        ops.files[nightly.REBUILD] = {"disks": [{"label": "bulk-d1", "role": "data"}]}
        st, _ = self.run_once(ops)
        self.assertEqual(st["parity"]["result"], "failed")
        self.assertFalse([x for x in ops.log if x in ("snapraid diff", "snapraid sync")])
        self.assertFalse([x for x in ops.log if x.startswith("snapraid scrub")])
        self.assertEqual(st["backup"]["result"], "ok")

    def test_broken_step_does_not_stop_the_others(self) -> None:
        """An exception in the parity step: recorded as failed, the backup check still runs."""
        ops = FakeOps()
        ops.snapraid = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]
        st, borg = self.run_once(ops)
        self.assertEqual(st["parity"]["result"], "failed")
        self.assertIn("boom", st["parity"]["error"])
        self.assertEqual(st["backup"]["check"]["result"], "ok")
        self.assertFalse(st["running"])

    def test_map_step(self) -> None:
        """Last step: no map file = none; a wrong place = warning + result file by nightly."""
        from omve import storage_map
        from omve.storage_map import Found

        st, _ = self.run_once(FakeOps())
        self.assertEqual(st["map"]["result"], "none")
        ops = FakeOps()
        ops.files[storage_map.EXPECTED] = {
            "fast_pool": "flash",
            "items": [
                {"id": "apps", "paths": [{"path": "/mnt/flash/apps", "expect": "fast"}], "protection": []}
            ],
        }
        ops.place_of = lambda p: Found("/dev/sda2", "ext4", "/dev/sda", "")  # type: ignore[method-assign]
        ops.system_disk = lambda: "/dev/sda"  # type: ignore[method-assign]
        st, _ = self.run_once(ops)
        self.assertEqual(st["map"]["result"], "warning")
        self.assertEqual(len(st["map"]["wrong"]), 1)
        res = ops.files[storage_map.RESULT]
        self.assertEqual((res["by"], res["items"][0]["state"]), ("nightly", "wrong"))

    def test_killed_borg_is_a_failure(self) -> None:
        """rc 137 (SIGKILL) is not a warning; rc 1 and 100-127 are."""
        self.assertFalse(nightly.borg_ok(137))
        self.assertFalse(nightly.borg_ok(2))
        self.assertTrue(nightly.borg_ok(1))
        self.assertTrue(nightly.borg_ok(107))
        ops = FakeOps()
        ops.create_in_namespace = lambda *a: Result(("x",), 137, "", "Killed")  # type: ignore[method-assign]
        st, _ = self.run_once(ops)
        self.assertEqual(st["backup"]["result"], "failed")



class CreateTest(unittest.TestCase):
    """create(): what goes into the Borg archive (inside the namespace)."""

    def create(self, ops: FakeOps) -> tuple[int, SimpleNamespace]:
        """Run create() with fake datasets; return rc and borg."""
        ops.datasets = lambda pool: [pool, f"{pool}/apps", f"{pool}/vms"]  # type: ignore[method-assign]
        ops.mount_snapshot = lambda ds: ops.log.append(f"snap {ds}") or True  # type: ignore[method-assign]
        borg = fake_borg()
        n = nightly.Nightly(ops=ops, borg=borg, conf_path=nightly.CONF, status_path="/status")  # type: ignore[arg-type]
        return n.create("a1"), borg

    def test_system_state_bound_and_passphrase_excluded(self) -> None:
        """Every system path bound; borg paths = pools + system; backup.pass excluded."""
        ops = FakeOps()
        ops.mount_system_path = lambda p: ops.log.append(f"bind {p}") or True  # type: ignore[method-assign]
        rc, borg = self.create(ops)
        self.assertEqual(rc, 0)
        binds = [x for x in ops.log if x.startswith("bind ")]
        self.assertEqual(binds, [f"bind {p}" for p in CONF["backup"]["system"]])
        self.assertNotIn("snap flash/vms", ops.log)
        args = borg.calls[0].split()
        self.assertEqual(args[-2:], ["flash", "system"])
        self.assertIn("pp:system/etc/omve/backup.pass", args)

    def test_failed_bind_is_a_warning(self) -> None:
        """A system path that cannot be mounted: rc 1 (warning), the archive is still made."""
        ops = FakeOps()
        ops.mount_system_path = lambda p: p != "/var/lib/omve"  # type: ignore[method-assign]
        rc, borg = self.create(ops)
        self.assertEqual(rc, 1)
        self.assertTrue(borg.calls)

    def test_backup_without_system(self) -> None:
        """An older nightly.json without `system`: only the pools, no passphrase exclude."""
        ops = FakeOps()
        ops.files["conf"] = {**CONF, "backup": {k: v for k, v in CONF["backup"].items() if k != "system"}}
        rc, borg = self.create(ops)
        self.assertEqual(rc, 0)
        args = borg.calls[0].split()
        self.assertEqual(args[-1], "flash")
        self.assertNotIn("pp:system/etc/omve/backup.pass", args)


if __name__ == "__main__":
    unittest.main()
