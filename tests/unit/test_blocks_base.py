"""Blocks preflight and base on a fake fresh OMV 8 (blocks/1-preflight-base.md, AC6, AC9)."""

import unittest

from omve import errors as E
from omve.blocks import base, preflight
from omve.engine.runner import EXIT_OK, EXIT_REBOOT
from omve.errors import OmveError, PreflightError
from tests.unit.helpers import Bench

PF = [preflight.BLOCK]
PF_BASE = [preflight.BLOCK, base.BLOCK]


def codes(exc: PreflightError) -> set[str]:
    """Codes of the failed checks."""
    return {p.code for p in exc.failed}


class PreflightTest(unittest.TestCase):
    """Every check runs; failures are listed together."""

    def setUp(self) -> None:
        """L1 profile on a fresh machine."""
        self.b = Bench("l1")
        base._warned.clear()

    def test_fresh_machine_passes(self) -> None:
        """Debian 13, OMV 8, net, KVM, disks present: all OK."""
        self.assertEqual(self.b.run(PF).exit_code, EXIT_OK)
        self.assertIn("internet", self.b.lines("[OK]"))

    def test_all_failures_listed(self) -> None:
        """Several problems at once give one error with every code."""
        w = self.b.sys.world
        w.os["VERSION_ID"] = "12"
        w.pkgs |= {"openmediavault-compose", "docker.io"}
        w.offline.add("docker.com")
        w.cpu = "flags : fpu"
        del w.byid["ata-DISK_B1"]
        w.byid["ata-DISK_A1"] = "/dev/sda"  # the system disk
        with self.assertRaises(PreflightError) as cm:
            self.b.run(PF)
        self.assertEqual(
            codes(cm.exception),
            {
                E.E_PREFLIGHT_OS,
                E.E_PREFLIGHT_COMPOSE,
                E.E_PREFLIGHT_DOCKERIO,
                E.E_PREFLIGHT_NET,
                E.E_PREFLIGHT_KVM,
                E.E_DISK_MISSING,
                E.E_DISK_SYSTEM,
            },
        )

    def test_omv_version_and_usb_system_disk(self) -> None:
        """OMV 7 fails; a USB system disk fails, also with --yes."""
        w = self.b.sys.world
        w.versions["openmediavault"] = "7.4.1"
        w.transports["/dev/sda"] = "usb"
        with self.assertRaises(PreflightError) as cm:
            self.b.run(PF, yes=True)
        self.assertEqual(codes(cm.exception), {E.E_PREFLIGHT_OMV, E.E_PREFLIGHT_USB})

    def test_usb_system_disk_allowed_by_flag(self) -> None:
        """--allow-usb-system-disk: the check passes with one [WARN]."""
        self.b.sys.world.transports["/dev/sda"] = "usb"
        self.assertEqual(self.b.run(PF, allow_usb_system_disk=True).exit_code, EXIT_OK)
        self.assertIn("system disk", self.b.lines("[OK]"))
        self.assertEqual(len([x for x in self.b.lines("[WARN]") if "/dev/sda" in x]), 1)

    def test_not_root_skips(self) -> None:
        """On the laptop nothing is checked."""
        ctx = self.b.ctx(plan=True)
        ctx.root = False
        self.assertEqual(list(preflight.steps(ctx)), [])


class BaseTest(unittest.TestCase):
    """Two stages around the kernel reboot; a re-run changes nothing."""

    def setUp(self) -> None:
        """L1 profile on a fresh machine with a swap partition on the system disk."""
        self.b = Bench("l1")
        base._warned.clear()
        w = self.b.sys.world
        w.swaps = [{"path": "/dev/sda3", "uuid": "1234-abcd", "partn": 3, "active": True}]
        w.files["/etc/fstab"] = (
            "# /etc/fstab\nUUID=root-uuid / ext4 errors=remount-ro 0 1\nUUID=1234-abcd none swap sw 0 0\n"
        )
        w.files["/usr/sbin/omv-installproxmox"] = 'x=1\n  kernelversion="6.17"\n'

    def boot_pve(self) -> None:
        """Reboot into the Proxmox kernel."""
        self.b.sys.world.kernel = "6.17.2-1-pve"
        self.b.sys.boot[0] = "boot-2"

    def test_plan_changes_nothing(self) -> None:
        """Plan lists stage-1 changes and records no action."""
        out = self.b.run(PF_BASE, plan=True)
        plans = self.b.lines("[PLAN]")
        self.assertIn("install the Proxmox kernel, then reboot", plans)
        self.assertIn("update the system (omv-upgrade)", plans)
        self.assertEqual((out.changes, self.b.sys.actions()), (0, []))

    def test_two_stages_then_nothing(self) -> None:
        """Stage 1 ends with a reboot; stage 2 finishes; the third run changes nothing."""
        w, s = self.b.sys.world, self.b.sys
        out = self.b.run(PF_BASE, yes=True)
        self.assertEqual((out.exit_code, out.reboot), (EXIT_REBOOT, "Proxmox kernel"))
        self.assertIn("proxmox-kernel-6.17", w.pkgs)
        self.assertIn("omv.tool omv-installproxmox 6.17", s.calls)
        self.assertFalse(w.dirty)
        self.assertEqual(w.confdb["conf.system.omvextras"]["docker"], False)
        # Same boot: the next run stops at once.
        self.assertEqual(self.b.run(PF_BASE).exit_code, EXIT_REBOOT)
        self.boot_pve()
        out = self.b.run(PF_BASE, yes=True)
        self.assertEqual(out.exit_code, EXIT_OK)
        self.assertFalse([p for p in w.pkgs if p.startswith("linux-image")])
        self.assertIn("/sys/module/zfs", w.paths)
        self.assertEqual(w.sysfs[base.ARC_PARAM], str(4 * base.GIB))
        self.assertIn("htop", w.pkgs)
        self.assertIn("intel-microcode", w.pkgs)
        self.assertIn("/dev/zram0", w.sysfs["/proc/swaps"])
        self.assertNotIn("openmediavault-writecache", w.pkgs)  # writecache: false in l1
        self.assertIn("# UUID=1234-abcd none swap sw 0 0", w.files["/etc/fstab"])
        self.assertIn("noatime,errors=remount-ro", w.files["/etc/fstab"])
        self.assertEqual(w.attrs["/dev/sda3"], "GUID:63")
        self.assertEqual(w.files[base.RESUME], "RESUME=none\n")
        self.assertIn("/boot/efi/EFI/BOOT/BOOTX64.EFI", w.paths)
        self.assertTrue(self.b.state.is_done("base.upgrade-pve"))
        before = list(s.calls)
        out = self.b.run(PF_BASE, yes=True)
        self.assertEqual((out.exit_code, out.changes), (EXIT_OK, 0))
        self.assertEqual(s.calls, before)

    def test_kernel_installed_not_running(self) -> None:
        """A Proxmox kernel installed but not booted: reboot without installing again."""
        self.b.sys.world.pkgs.add("proxmox-kernel-6.17")
        out = self.b.run(PF_BASE, yes=True)
        self.assertEqual(out.exit_code, EXIT_REBOOT)
        self.assertNotIn("omv.tool omv-installproxmox 6.17", self.b.sys.calls)

    def test_zfs_dkms_is_fatal(self) -> None:
        """zfs-dkms means the plugin did not use the Proxmox kernel's ZFS."""
        self.boot_pve()
        self.b.sys.world.pkgs |= {"zfs-dkms", "proxmox-kernel-6.17"}
        with self.assertRaises(OmveError) as cm:
            self.b.run(PF_BASE, yes=True)
        self.assertEqual(cm.exception.code, E.E_ZFS_DKMS)

    def test_writecache_true_then_false(self) -> None:
        """true: on, flushed daily; switched to false later: enable false, plugin kept."""
        self.boot_pve()
        w = self.b.sys.world
        w.confdb["conf.service.writecache"] = {"enable": False, "flush_daily": False}
        b = Bench(
            "l1",
            {
                "server.yaml": "admin: {user: sysadmin}\nsmb: {user: smbuser}\nfeatures: {docker: false}\n"
                "system: {writecache: true}\n"
            },
        )
        b.sys = self.b.sys
        b.run([base.BLOCK], yes=True)
        self.assertEqual(w.confdb["conf.service.writecache"], {"enable": True, "flush_daily": True})
        self.assertIsNotNone(b.state.get("writecache_applied"))
        self.assertIn("writecache changed: a reboot is advised when the run ends", b.lines("[WARN]"))
        b2 = Bench("l1")  # writecache: false
        b2.sys, b2.state = b.sys, b.state
        b2.run([base.BLOCK], yes=True)
        self.assertEqual(w.confdb["conf.service.writecache"]["enable"], False)
        self.assertIn("openmediavault-writecache", w.pkgs)
        self.assertEqual(b2.run([base.BLOCK]).changes, 0)

    def test_arc_from_profile_and_unavailable_package(self) -> None:
        """arc_max_gib wins; a package missing from the repositories is skipped with a warning."""
        self.boot_pve()
        self.b.sys.world.unavailable.add("fastfetch")
        b = Bench(
            "l1",
            {
                "server.yaml": "admin: {user: sysadmin}\nsmb: {user: smbuser}\n"
                "memory: {arc_max_gib: 2}\nsystem: {writecache: false}\n"
            },
        )
        b.sys = self.b.sys
        self.assertEqual(b.run([base.BLOCK], yes=True).exit_code, EXIT_OK)
        self.assertEqual(b.sys.world.sysfs[base.ARC_PARAM], str(2 * base.GIB))
        self.assertIn("fastfetch is not in the repositories: skipped", b.lines("[WARN]"))
        self.assertNotIn("fastfetch", b.sys.world.pkgs)


if __name__ == "__main__":
    unittest.main()
