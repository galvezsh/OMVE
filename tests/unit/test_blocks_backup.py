"""Block backup on a fake machine (blocks/7-backup-nightly.md, AC21b)."""

import json
import unittest

from omve import errors as E
from omve.blocks import backup, storage
from omve.engine.runner import EXIT_OK
from omve.errors import OmveError
from tests.unit.helpers import Bench


def after_storage(fixture: str) -> Bench:
    """A machine where the storage block already ran."""
    b = Bench(fixture)
    b.sys.world.groups["omve-media"] = 2100
    b.run([storage.BLOCK], yes=True)
    return b


class BackupTest(unittest.TestCase):
    """Repository, share, OMV repo, nightly.json, timer."""

    def test_l1_array_then_nothing(self) -> None:
        """Repo in backups/borg on the backups disk; parity on in nightly.json; re-run 0."""
        b = after_storage("l1")
        w = b.sys.world
        self.assertEqual(b.run([backup.BLOCK], yes=True).exit_code, EXIT_OK)
        repo = "/srv/dev-disk-by-uuid-uuid-bulk-d2/backups/borg"
        self.assertIn(repo, w.borg_repos)
        self.assertEqual(w.owners[backup.PASS_FILE], ("root", "root", 0o600))
        shares = {s["name"]: s for s in w.confdb["conf.system.sharedfolder"]}
        self.assertEqual(shares["omve-backups"]["reldirpath"], "backups/borg/")
        self.assertEqual(w.confdb["conf.service.borgbackup.repo"][0]["skipinit"], True)
        conf = json.loads(w.files[backup.CONF])
        self.assertEqual(conf["backup"]["repo"], repo)
        self.assertNotIn("flash/docker", conf["backup"]["skip"])
        self.assertEqual(conf["backup"]["cache"], "/var/cache/omve/borg")
        self.assertEqual(conf["backup"]["system"], list(backup.SYSTEM_STATE))
        self.assertFalse([e for e in conf["backup"]["exclude"] if "omve/cache" in e])
        self.assertEqual(w.owners[backup.CACHE_DIR], ("root", "root", 0o700))
        self.assertIn("flash/apps/transmission/incomplete", conf["backup"]["skip"])
        self.assertEqual(conf["parity"]["conf"], "/etc/snapraid/bulk.conf")
        self.assertIn("OnCalendar=*-*-* 01:30:00", w.files[backup.TIMER])
        self.assertEqual(b.run([backup.BLOCK], yes=True).changes, 0)

    def test_l2_zfs_place(self) -> None:
        """hdd zfs: repo in <hdd>/backups/borg; no parity."""
        b = after_storage("l2")
        b.run([backup.BLOCK], yes=True)
        conf = json.loads(b.sys.world.files[backup.CONF])
        self.assertTrue(conf["backup"]["repo"].endswith("/backups/borg"))
        self.assertFalse(conf["parity"]["enabled"])

    def test_wrong_passphrase_is_fatal(self) -> None:
        """An existing repo made with another passphrase."""
        b = after_storage("l1")
        b.sys.world.borg_repos["/srv/dev-disk-by-uuid-uuid-bulk-d2/backups/borg"] = "other"
        with self.assertRaises(OmveError) as cm:
            b.run([backup.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_BACKUP_PASS)

    def test_folder_with_files_is_fatal(self) -> None:
        """A non-empty folder that is no repository is never initialised."""
        b = after_storage("l1")
        b.sys.world.dirs["/srv/dev-disk-by-uuid-uuid-bulk-d2/backups/borg"] = "files"
        with self.assertRaises(OmveError) as cm:
            b.run([backup.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_BACKUP_NOTREPO)

    def test_little_room_only_warns(self) -> None:
        """Not enough free space for the first archive: warning, the run goes on."""
        b = after_storage("l1")
        b.sys.world.free = 1
        b.sys.world.paths.add("/srv/dev-disk-by-uuid-uuid-bulk-d2/backups")
        self.assertEqual(b.run([backup.BLOCK], yes=True).exit_code, EXIT_OK)


    def test_backup_off_copies_no_system_state(self) -> None:
        """features.backup false (array: parity only): system [] and no cache step."""
        b = Bench(
            "l1",
            {"server.yaml": "admin: {user: sysadmin}\nsmb: {user: smbuser}\nfeatures: {backup: false}\n"},
        )
        b.sys.world.groups["omve-media"] = 2100
        b.run([storage.BLOCK], yes=True)
        b.run([backup.BLOCK], yes=True)
        conf = json.loads(b.sys.world.files[backup.CONF])
        self.assertEqual(conf["backup"]["system"], [])
        self.assertNotIn(backup.CACHE_DIR, b.sys.world.owners)


if __name__ == "__main__":
    unittest.main()
