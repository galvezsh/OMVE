"""Array tier (hdd type: array) on a fake machine (blocks/4-array.md, AC12, AC13, AC15)."""

import unittest
from pathlib import Path

from omve import errors as E
from omve.blocks import array, storage
from omve.engine.runner import EXIT_OK
from omve.errors import Aborted, OmveError
from tests.fake import ROOT_MNTENT
from tests.unit.helpers import Bench

L1 = (Path(__file__).parents[2] / "tests/fixtures/profiles/l1/storage.yaml").read_text()
GROW = """fast:
  pool: flash
  vdevs:
    - mirror: [nvme-DISK_N1, nvme-DISK_N2]
hdd:
  type: array
  name: bulk
  data: [ata-DISK_A1, ata-DISK_A2, ata-DISK_B2]
  parity: [ata-DISK_B1]
  min_free: 1G
backups:
  on: hdd
  disk: ata-DISK_A2
folders:
  - path: media
    owner: {group: omve-media, mode: "2770", acl: true}
    share: {name: media, smb: true}
"""


class ArrayTest(unittest.TestCase):
    """L1: XFS per disk, OMV mounts, MergerFS, SnapRAID, bind mount, folders, shares."""

    def setUp(self) -> None:
        """L1 on a machine after access; media group exists."""
        self.b = Bench("l1")
        self.b.sys.world.groups["omve-media"] = 2100

    def test_l1_from_empty_disks_then_nothing(self) -> None:
        """Every piece made once; a re-run changes nothing."""
        w = self.b.sys.world
        self.assertEqual(self.b.run([storage.BLOCK], yes=True).exit_code, EXIT_OK)
        self.assertEqual(sorted(x["label"] for x in w.xfs.values()), ["bulk-d1", "bulk-d2", "bulk-p1"])
        pool = w.confdb["conf.service.mergerfs.pool"][0]
        self.assertEqual(len(pool["paths"].split(":")), 2)
        self.assertEqual((pool["minfreespace"], pool["minfreespaceunit"]), (1, "G"))
        drives = {d["name"]: d for d in w.confdb["conf.service.snapraid.drive"]}
        self.assertEqual(set(drives), {"bulk-d1", "bulk-d2", "bulk-p1", "bulk-content"})
        self.assertTrue(drives["bulk-p1"]["parity"] and not drives["bulk-p1"]["content"])
        self.assertEqual(drives["bulk-content"]["mntentref"], ROOT_MNTENT)  # /snapraid.content on the SSD
        self.assertTrue(drives["bulk-content"]["content"] and not drives["bulk-content"]["data"])
        self.assertIn("/mnt/bulk", w.mounts)
        self.assertIn("/mnt/bulk", w.immutable)
        self.assertTrue(any(p.startswith("/srv/dev-disk-by-uuid-") for p in w.immutable))
        self.assertIn('"name": "bulk"', w.files["/etc/omve/array.json"])
        self.assertIn(("/srv/dev-disk-by-uuid-uuid-bulk-d1/media", "omve-media"), w.acls)
        rules = w.confdb["conf.service.snapraid.rule"]
        self.assertEqual([(r["rule1"], r["rtype"]) for r in rules], [("/backups/", 0)])
        shares = {s["name"]: s for s in w.confdb["conf.system.sharedfolder"]}
        self.assertEqual(shares["media"]["reldirpath"], "media/")
        self.assertEqual(shares["backups"]["mntentref"], "mnt-uuid-bulk-d2")  # backups.disk = A2
        before = list(self.b.sys.calls)
        self.assertEqual(self.b.run([storage.BLOCK], yes=True).changes, 0)
        self.assertEqual(self.b.sys.calls, before)

    def test_no_root_entry_reports_the_content_drive(self) -> None:
        """OMV without its `/` mount entry: no content drive, the SnapRAID check keeps reporting it."""
        w = self.b.sys.world
        w.confdb["conf.system.filesystem.mountpoint"] = []
        with self.assertRaises(OmveError):
            self.b.run([storage.BLOCK], yes=True)
        names = {d["name"] for d in w.confdb.get("conf.service.snapraid.drive", [])}
        self.assertNotIn("bulk-content", names)
        self.assertIsNotNone(array._snapraid_check(self.b.ctx()))

    def test_reused_disks_never_formatted(self) -> None:
        """Disks already labelled bulk-dN/pN are kept as they are."""
        w = self.b.sys.world
        for n, (d, lab) in enumerate(
            (("ata-DISK_A1", "bulk-d1"), ("ata-DISK_A2", "bulk-d2"), ("ata-DISK_B1", "bulk-p1"))
        ):
            w.xfs[d] = {"label": lab, "uuid": f"u{n}"}
            w.paths.add(f"/dev/disk/by-id/{d}-part1")
        self.b.run([storage.BLOCK], yes=True)
        self.assertFalse([c for c in self.b.sys.calls if c.startswith("disks.prepare_xfs")])

    def test_wrong_role_is_fatal(self) -> None:
        """A parity label on a data disk: never relabelled."""
        w = self.b.sys.world
        w.xfs["ata-DISK_A1"] = {"label": "bulk-p1", "uuid": "u1"}
        w.paths.add("/dev/disk/by-id/ata-DISK_A1-part1")
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ARRAY_ROLE)

    def test_dirty_disk_needs_wipe_and_typed_name(self) -> None:
        """Data on a disk: error without wipe; with wipe a typed confirmation (never --yes)."""
        self.b.sys.world.disk_state["ata-DISK_A2"] = "data"
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_STORAGE_NOTEMPTY)
        b = Bench("l1", {"storage.yaml": GROW.replace("  name: bulk\n", "  name: bulk\n  wipe: true\n")})
        b.sys.world.disk_state["ata-DISK_A2"] = "data"
        with self.assertRaises(Aborted):
            b.run([storage.BLOCK], yes=True)
        self.assertFalse([c for c in b.sys.calls if c.startswith("disks.prepare_xfs")])

    def test_small_parity_is_fatal(self) -> None:
        """Parity smaller than the biggest data disk stops before anything is made."""
        self.b.sys.world.sizes["/dev/sdd"] = 8 * 1024**3
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ARRAY_PARITY)
        self.assertEqual(self.b.sys.world.xfs, {})

    def test_grow_adds_a_data_disk_live(self) -> None:
        """A new data disk: labelled d3, mounted, MergerFS branch added live, SnapRAID drive, folders."""
        w = self.b.sys.world
        self.b.run([storage.BLOCK], yes=True)
        b = Bench("l1", {"storage.yaml": GROW})
        b.sys, b.state = self.b.sys, self.b.state
        b.run([storage.BLOCK], yes=True)
        self.assertEqual(w.xfs["ata-DISK_B2"]["label"], "bulk-d3")
        live = w.xattrs["/srv/mergerfs/bulk/.mergerfs"]["user.mergerfs.srcmounts"]
        self.assertEqual(len(live.split(":")), 3)
        self.assertIn("bulk-d3", {d["name"] for d in w.confdb["conf.service.snapraid.drive"]})
        self.assertIn(("/srv/dev-disk-by-uuid-uuid-bulk-d3/media", "omve-media"), w.acls)
        self.assertEqual(b.run([storage.BLOCK], yes=True).changes, 0)

    def swap(self, old: str, new: str) -> Bench:
        """The finished L1 array with one disk dead and another one in its place in the profile."""
        w = self.b.sys.world
        self.b.run([storage.BLOCK], yes=True)
        del w.byid[old], w.xfs[old]
        b = Bench("l1", {"storage.yaml": L1.replace(old, new)})
        b.sys, b.state = self.b.sys, self.b.state
        return b

    def test_replaced_data_disk(self) -> None:
        """The new disk takes label and UUID, is rebuilt, and nothing changes in MergerFS/SnapRAID."""
        w = self.b.sys.world
        b = self.swap("ata-DISK_A1", "ata-DISK_B2")
        pool = dict(w.confdb["conf.service.mergerfs.pool"][0])
        drives = list(w.confdb["conf.service.snapraid.drive"])
        b.run([storage.BLOCK], yes=True)
        self.assertEqual(w.xfs["ata-DISK_B2"], {"label": "bulk-d1", "uuid": "uuid-bulk-d1"})
        self.assertEqual(w.confdb["conf.service.mergerfs.pool"][0], pool)
        self.assertEqual(w.confdb["conf.service.snapraid.drive"], drives)
        fixes = self.b.sys.actions("disks.snapraid_fix")
        self.assertEqual(len(fixes), 1)
        self.assertIn("bulk-d1", fixes[0])
        media = "/srv/dev-disk-by-uuid-uuid-bulk-d1/media"
        self.assertIn(f"files.fix_tree {media} root omve-media 1528 omve-media", self.b.sys.calls)
        self.assertNotIn(array.REBUILD_JSON, w.files)
        self.assertEqual(b.run([storage.BLOCK], yes=True).changes, 0)

    def test_same_disk_came_back_empty(self) -> None:
        """A disk of the array wiped by mistake: same label and UUID again, rebuilt."""
        w = self.b.sys.world
        self.b.run([storage.BLOCK], yes=True)
        del w.xfs["ata-DISK_A2"]
        w.disk_state["ata-DISK_A2"] = "free"
        self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(w.xfs["ata-DISK_A2"], {"label": "bulk-d2", "uuid": "uuid-bulk-d2"})
        self.assertIn("bulk-d2", self.b.sys.actions("disks.snapraid_fix")[0])

    def test_replaced_parity_disk(self) -> None:
        """A parity disk: SnapRAID calls it `parity`; no folders to fix."""
        b = self.swap("ata-DISK_B1", "ata-DISK_B2")
        self.b.sys.calls.clear()
        b.run([storage.BLOCK], yes=True)
        self.assertEqual(b.sys.world.xfs["ata-DISK_B2"]["label"], "bulk-p1")
        self.assertIn(" parity ", b.sys.actions("disks.snapraid_fix")[0])
        self.assertFalse(b.sys.actions("files.fix_tree"))

    def test_rebuild_with_losses_stays_pending(self) -> None:
        """Files that cannot be rebuilt: E-ARRAY-REBUILD, still pending, tried again next time."""
        w = self.b.sys.world
        b = self.swap("ata-DISK_A1", "ata-DISK_B2")
        w.fix_ok = False
        with self.assertRaises(OmveError) as cm:
            b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ARRAY_REBUILD)
        self.assertIn("bulk-d1", w.files[array.REBUILD_JSON])
        w.fix_ok = True
        b.run([storage.BLOCK], yes=True)
        self.assertNotIn(array.REBUILD_JSON, w.files)

    def test_old_disk_still_connected(self) -> None:
        """Swapped in the profile with the old disk still plugged: refused, nothing formatted."""
        w = self.b.sys.world
        dev = w.byid["ata-DISK_A1"]
        xfs = w.xfs
        b = self.swap("ata-DISK_A1", "ata-DISK_B2")
        w.byid["ata-DISK_A1"] = dev
        with self.assertRaises(OmveError) as cm:
            b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ARRAY_GONE)
        self.assertNotIn("ata-DISK_B2", xfs)

    def test_dead_disk_only_deleted_from_the_profile(self) -> None:
        """A dead disk removed from the profile without a replacement: a clear error."""
        b = self.swap("ata-DISK_A1", "ata-DISK_A1")
        text = L1.replace("[ata-DISK_A1, ata-DISK_A2]", "[ata-DISK_A2]")
        self.assertNotEqual(text, L1)
        c = Bench("l1", {"storage.yaml": text})
        c.sys, c.state = b.sys, b.state
        with self.assertRaises(OmveError) as cm:
            c.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ARRAY_GONE)


if __name__ == "__main__":
    unittest.main()
