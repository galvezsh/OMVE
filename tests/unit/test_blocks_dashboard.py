"""Block dashboard on a fake machine."""

import unittest

from omve.blocks import dashboard
from tests.unit.helpers import Bench


class DashboardTest(unittest.TestCase):
    """Language, events.conf, plugin built from the tree."""

    def test_fresh_then_nothing(self) -> None:
        """Files written; plugin built and installed once (version from DEBIAN/control)."""
        b = Bench("l1")
        w = b.sys.world
        w.files[f"{dashboard.plugin_src()}/DEBIAN/control"] = (
            "Package: openmediavault-omve\nVersion: 0.28.0\n"
        )
        w.versions["plugin"] = "0.28.0"
        b.run([dashboard.BLOCK], yes=True)
        self.assertEqual(w.files[dashboard.EVENTS_CONF], "DIR=/var/lib/omve/events\nKEEP_MONTHS=12\n")
        self.assertEqual(w.owners["/var/lib/omve/events"], ("root", "root", 0o700))
        self.assertIn("/etc/omve/language", w.files)
        self.assertEqual(b.run([dashboard.BLOCK], yes=True).changes, 0)


if __name__ == "__main__":
    unittest.main()
