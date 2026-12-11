"""Block health on a fake machine (blocks/6-vms-health-dashboard.md)."""

import unittest
from pathlib import Path

from omve.blocks import health
from omve.engine.runner import EXIT_OK
from tests.unit.helpers import Bench

ROOT = Path(__file__).parents[2]


class HealthTest(unittest.TestCase):
    """SMART, scrubs, snapshots, spindown, mail."""

    def setUp(self) -> None:
        """L1: array of 3 SATA disks (sdb sdc sdd), fast pool of NVMe, system disk sda."""
        self.b = Bench("l1")
        self.w = self.b.sys.world

    def test_fresh_then_nothing(self) -> None:
        """Everything set once; a re-run changes nothing."""
        self.assertEqual(self.b.run([health.BLOCK], yes=True).exit_code, EXIT_OK)
        db = self.w.confdb
        s = db["conf.service.smartmontools"]
        self.assertEqual((s["enable"], s["powermode"], s["interval"]), (True, "standby", 1800))
        devs = {d["devicefile"] for d in db["conf.service.smartmontools.device"]}
        self.assertIn("/dev/sda", devs)  # system disk too
        self.assertEqual(len(devs), 6)  # 2 NVMe + 3 array + system
        jobs = {j["comment"] for j in db["conf.service.smartmontools.job"]}
        self.assertIn("OMVE S system", jobs)
        self.assertIn("OMVE L ata-DISK_A1", jobs)
        self.assertEqual([j["pool"] for j in db["conf.service.zfs.scrubjob"]], ["flash"])
        snaps = {j["comment"]: j for j in db["conf.service.zfs.snapshotjob"]}
        self.assertIn("OMVE daily flash/apps/transmission", snaps)
        self.assertFalse(self.w.dirty)
        before = list(self.b.sys.calls)
        self.assertEqual(self.b.run([health.BLOCK], yes=True).changes, 0)
        self.assertEqual(self.b.sys.calls, before)

    def test_app_with_unsnapshotted_child_is_not_recursive(self) -> None:
        """transmission/incomplete has snapshots: {}: per-dataset jobs, the child gets none."""
        plan = health.snapshot_plan(self.b.ctx())
        self.assertIn(("flash/apps/transmission", "daily", 7, False), plan)
        self.assertFalse([x for x in plan if x[0].endswith("/incomplete")])

    def test_spindown_hdparm_and_hd_idle(self) -> None:
        """APM disks get hdparm (code 240 for 20 min); the others hd-idle."""
        self.w.pkgs.add("hd-idle")
        self.w.apm.add("/dev/sdb")
        self.b.run([health.BLOCK], yes=True)
        hp = self.w.confdb["conf.system.hdparm"]
        self.assertEqual([(e["devicefile"], e["spindowntime"]) for e in hp], [("/dev/sdb", 240)])
        text = self.w.files[health.HD_IDLE]
        self.assertIn("START_HD_IDLE=true", text)
        self.assertIn("-a /dev/disk/by-id/ata-DISK_A2 -i 1200", text)
        self.assertNotIn("DISK_A1", text)
        self.assertIn("hd-idle.service", self.w.units)

    def test_hd_idle_off_when_unused(self) -> None:
        """No disk needs it: START_HD_IDLE=false and the unit disabled (it failed at every boot)."""
        b = Bench("l2")
        b.sys.world.pkgs.add("hd-idle")
        b.sys.world.units.add("hd-idle.service")
        b.sys.world.apm.update({"/dev/sdb", "/dev/sdc", "/dev/sdd", "/dev/sde"})
        b.run([health.BLOCK], yes=True)
        self.assertIn("START_HD_IDLE=false", b.sys.world.files[health.HD_IDLE])
        self.assertNotIn("hd-idle.service", b.sys.world.units)

    def test_system_image(self) -> None:
        """fsarchiver into the backups share, Docker folders excluded, weekly timer."""
        self.w.confdb["conf.system.sharedfolder"] = [{"uuid": "sf-backups", "name": "backups"}]
        self.b.run([health.BLOCK], yes=True)
        bk = self.w.confdb["conf.system.backup"]
        self.assertEqual(
            (bk["sharedfolderref"], bk["method"], bk["keep"], bk["keepmode"]),
            ("sf-backups", "fsarchiver", 4, "count"),
        )
        self.assertIn("--exclude=/var/lib/containerd", bk["extraoptions"])
        self.assertIn("--exclude=/var/cache/omve", bk["extraoptions"])
        self.assertIn("--exclude=/snapraid.content*", bk["extraoptions"])
        self.assertIn("omve-sysbackup.timer", self.w.units)
        self.assertEqual(self.b.run([health.BLOCK], yes=True).changes, 0)

    def test_spindown_codes(self) -> None:
        """hdparm -S codes."""
        self.assertEqual(
            [health.spindown_code(m) for m in (1, 20, 21, 60, 330, 1440)], [12, 240, 241, 242, 251, 251]
        )

    def test_no_mail_only_warns(self) -> None:
        """L2 has no mail: and notifications are off: a warning, nothing set."""
        b = Bench("l2")
        b.run([health.BLOCK], yes=True)
        self.assertTrue(any("no `mail:`" in ln for ln in b.lines("[WARN]")))
        self.assertFalse(b.sys.actions("omv.call EmailNotification"))

    def test_mail(self) -> None:
        """With mail: OMV notification settings, app password without its spaces, test mail sent."""
        fix = ROOT / "tests/fixtures/profiles/l1"
        server = (fix / "server.yaml").read_text().replace("you@example.com", "owner@example.com")
        secrets = (fix / "secrets.env").read_text().replace("mail-app-password", "abcd efgh ijkl mnop")
        b = Bench("l1", {"server.yaml": server, "secrets.env": secrets})
        b.run([health.BLOCK], yes=True)
        m = b.sys.world.confdb["conf.system.notification.email"]
        self.assertEqual(
            (m["primaryemail"], m["password"], m["server"]),
            ("owner@example.com", "abcdefghijklmnop", "smtp.gmail.com"),
        )
        self.assertTrue(b.sys.actions("omv.call EmailNotification sendTestEmail"))
        self.assertEqual(b.run([health.BLOCK], yes=True).changes, 0)


if __name__ == "__main__":
    unittest.main()
