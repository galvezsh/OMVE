"""Block storage (ZFS tiers) on a fake machine (blocks/3-storage.md, AC12-AC15)."""

import unittest

from omve import errors as E
from omve.blocks import storage
from omve.engine.runner import EXIT_OK
from omve.errors import Aborted, OmveError
from tests.unit.helpers import Bench

L2_GROW = """fast:
  pool: flash
  vdevs: [{mirror: [nvme-DISK_N1, nvme-DISK_N2]}]
hdd:
  type: zfs
  name: tank
  vdevs: [{mirror: [ata-DISK_A1, ata-DISK_A2]}, {mirror: [ata-DISK_B1, ata-DISK_B2]}]
folders:
  - path: media
    share: {name: media, smb: true}
"""


class StorageTest(unittest.TestCase):
    """Pools created or imported, datasets, owners, shares, guards; data never erased silently."""

    def setUp(self) -> None:
        """L2 profile on a machine after access."""
        self.b = Bench("l2")

    def test_l2_from_empty_disks_then_nothing(self) -> None:
        """Two pools, fixed places, folders, OMV shares, Samba; guards set before mounting."""
        w = self.b.sys.world
        out = self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(out.exit_code, EXIT_OK)
        self.assertEqual(set(w.pools), {"flash", "tank"})
        self.assertEqual(w.pools["flash"]["autotrim"], "on")
        for ds in ("flash/omve", "tank/backups", "tank/media", "flash/projects"):
            self.assertIn(ds, w.datasets)
        self.assertNotIn("flash/docker", w.datasets)  # Docker data stays on the system disk
        self.assertEqual(w.datasets["tank/media"]["recordsize"], "1M")
        self.assertEqual(w.owners["/mnt/flash/omve"], ("root", "root", 0o700))
        self.assertEqual({s["name"] for s in w.confdb["conf.system.sharedfolder"]}, {"backups", "media"})
        self.assertEqual(len(w.confdb["conf.service.smb.share"]), 1)
        self.assertIn("auth_audit:2", w.smb["extraoptions"])
        self.assertEqual(w.immutable, {"/mnt/flash", "/mnt/tank"})
        self.assertTrue(self.b.state.get("guard:/mnt/tank"))
        self.assertFalse(w.dirty)
        before = list(self.b.sys.calls)
        self.assertEqual(self.b.run([storage.BLOCK], yes=True).changes, 0)
        self.assertEqual(self.b.sys.calls, before)

    def test_samba_down_is_started(self) -> None:
        """Samba failed (OMV restarts it in bursts): the next run starts it; systemd retries by itself."""
        w = self.b.sys.world
        self.b.run([storage.BLOCK], yes=True)
        self.assertIn("Restart=on-failure", w.files[storage.SMB_DROPIN])
        w.units.discard("smbd.service")
        self.assertEqual(self.b.run([storage.BLOCK], yes=True).changes, 1)
        self.assertIn("smbd.service", w.units)

    def test_disks_with_data_need_wipe_and_typed_name(self) -> None:
        """Data on a disk: error without wipe; with wipe a typed confirmation that --yes never gives."""
        self.b.sys.world.disk_state["ata-DISK_A1"] = "data"
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_STORAGE_NOTEMPTY)
        self.assertNotIn("tank", self.b.sys.world.pools)
        one_vdev = L2_GROW.replace(", {mirror: [ata-DISK_B1, ata-DISK_B2]}", "")
        b = Bench("l2", {"storage.yaml": one_vdev.replace("  name: tank\n", "  name: tank\n  wipe: true\n")})
        b.sys.world.disk_state["ata-DISK_A1"] = "data"
        with self.assertRaises(Aborted):
            b.run([storage.BLOCK], yes=True)
        self.assertNotIn("disks.wipe ata-DISK_A1", b.sys.calls)

    def test_import_instead_of_create(self) -> None:
        """A pool found by the scan is imported, never created; its data stays."""
        w = self.b.sys.world
        w.importable["tank"] = {
            "mountpoint": "/mnt/tank",
            "vdevs": [("mirror", ["ata-DISK_A1", "ata-DISK_A2"])],
            "feature@block_cloning": "active",
        }
        w.disk_state.update({"ata-DISK_A1": "data", "ata-DISK_A2": "data"})
        self.b.run([storage.BLOCK], yes=True)
        self.assertIn("zfs.import_pool tank 123", self.b.sys.calls)
        self.assertFalse(
            [c for c in self.b.sys.calls if c.startswith(("zfs.create_pool tank", "disks.wipe"))]
        )

    def test_busy_or_missing_disk(self) -> None:
        """A busy disk stops the run."""
        self.b.sys.world.disk_state["ata-DISK_A2"] = "busy"
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_DISK_BUSY)

    def test_guard_refuses_files_in_mountpoint(self) -> None:
        """Files on the system disk under the mountpoint: stop, move them by hand."""
        self.b.sys.world.dirs["/mnt/tank"] = "files"
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_STORAGE_NOTEMPTY)

    def test_overlap_with_existing_folder(self) -> None:
        """A dataset over a folder that already holds files: stop."""
        w = self.b.sys.world
        self.b.run([storage.BLOCK], yes=True)
        del w.datasets["flash/projects"]
        w.dirs["/mnt/flash/projects"] = "files"
        with self.assertRaises(OmveError) as cm:
            self.b.run([storage.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_STORAGE_OVERLAP)

    def test_grow_needs_typed_confirmation(self) -> None:
        """A new vdev in the profile: typed confirmation (refused with --yes), then zpool add."""
        self.b.run([storage.BLOCK], yes=True)
        b = Bench("l2", {"storage.yaml": L2_GROW})
        b.sys, b.state = self.b.sys, self.b.state
        with self.assertRaises(Aborted):
            b.run([storage.BLOCK], yes=True)
        b.out.seek(0)
        ctx = b.ctx()
        ctx.ui._tty_factory = lambda: _Typed("tank\n")
        from omve.engine.runner import Runner

        Runner(ctx, sleep=lambda s: None).run([storage.BLOCK])
        self.assertEqual(len(b.sys.world.pools["tank"]["vdevs"]), 2)

    def test_block_cloning_declined_is_remembered(self) -> None:
        """No to block cloning: warning, remembered, not asked again."""
        w = self.b.sys.world
        self.b.run([storage.BLOCK], yes=True)
        w.pools["tank"]["feature@block_cloning"] = "disabled"
        self.b.run([storage.BLOCK])  # no terminal = no
        self.assertTrue(self.b.state.get("block_cloning_declined:tank"))
        self.assertEqual(self.b.run([storage.BLOCK]).changes, 0)

    def test_l3_backups_on_fast(self) -> None:
        """No hdd tier: backups dataset and share on the fast pool."""
        b = Bench("l3")
        b.run([storage.BLOCK], yes=True)
        self.assertIn("flash/backups", b.sys.world.datasets)


class _Typed:
    """A terminal that types fixed lines."""

    def __init__(self, text: str) -> None:
        """Lines to give."""
        self.lines = text.splitlines(keepends=True)

    def write(self, s: str) -> int:
        """Ignore output."""
        return len(s)

    def flush(self) -> None:
        """Nothing."""

    def readline(self) -> str:
        """Next typed line."""
        return self.lines.pop(0) if self.lines else ""


if __name__ == "__main__":
    unittest.main()
