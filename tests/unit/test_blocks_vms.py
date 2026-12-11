"""Block vms on a fake machine (AC19)."""

import unittest

from omve.blocks import vms
from omve.engine.runner import EXIT_OK
from tests.unit.helpers import Bench

DEBIAN = "#ON_BOOT=start\n#ON_SHUTDOWN=suspend\n#SHUTDOWN_TIMEOUT=300\n#PARALLEL_SHUTDOWN=0\nURIS=default\n"


class VmsTest(unittest.TestCase):
    """Plugin, libvirt-guests, pool."""

    def test_fresh_then_nothing(self) -> None:
        """Plugin installed, keys set (rest of the conffile kept), pool running + autostart; re-run 0."""
        b = Bench("l1")
        w = b.sys.world
        w.files[vms.GUESTS] = DEBIAN
        self.assertEqual(b.run([vms.BLOCK], yes=True).exit_code, EXIT_OK)
        self.assertIn("openmediavault-kvm", w.pkgs)
        text = w.files[vms.GUESTS]
        self.assertIn("ON_SHUTDOWN=shutdown\n", text)
        self.assertIn("PARALLEL_SHUTDOWN=4\n", text)
        self.assertIn("#ON_BOOT=start\n", text)
        self.assertEqual(text.count("SHUTDOWN_TIMEOUT="), 1)
        self.assertEqual(
            w.vpools["omve-vms"], {"State": "running", "Autostart": "yes", "Target": "/mnt/flash/vms"}
        )
        before = list(b.sys.calls)
        self.assertEqual(b.run([vms.BLOCK], yes=True).changes, 0)
        self.assertEqual(b.sys.calls, before)

    def test_off_touches_nothing(self) -> None:
        """features.vms false: the block is skipped, nothing installed."""
        from dataclasses import replace

        b = Bench("l1")
        srv = b.profile.server
        b.profile = replace(b.profile, server=replace(srv, features=replace(srv.features, vms=False)))
        b.run([vms.BLOCK], yes=True)
        self.assertEqual(b.sys.actions(), [])


if __name__ == "__main__":
    unittest.main()
