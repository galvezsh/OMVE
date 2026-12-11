"""`omve apps` on a fake machine (AC18)."""

import unittest

from omve import apps_cmd
from omve.engine.runner import EXIT_OK, EXIT_USAGE
from omve.errors import OmveError
from tests.unit.helpers import Bench


class AppsCmdTest(unittest.TestCase):
    """list / up / down / logs / update."""

    def setUp(self) -> None:
        """L1 with transmission running and a leftover project."""
        self.b = Bench("l1")
        w = self.b.sys.world
        c = {
            "service": "transmission",
            "state": "running",
            "health": "healthy",
            "image": "lscr.io/x",
            "update": "auto",
        }
        w.projects["transmission"] = {"containers": [c]}
        w.projects["old"] = {
            "containers": [{"service": "web", "state": "exited", "health": "", "image": "y"}]
        }

    def run_cmd(self, action: str, app: str | None = None, follow: bool = False) -> int:
        """Run one action."""
        return apps_cmd.run(self.b.profile, self.b.sys, self.b.ctx().ui, action, app, follow)

    def test_list(self) -> None:
        """Every app and leftover, one line per service."""
        self.assertEqual(self.run_cmd("list"), EXIT_OK)
        out = self.b.out.getvalue()
        self.assertIn("transmission", out)
        self.assertIn("old (not in the profile)", out)
        self.assertIn("auto", out)

    def test_actions(self) -> None:
        """Compose in the app folder; down of a leftover by project name only; update via omve-update."""
        self.assertEqual(self.run_cmd("up", "transmission"), EXIT_OK)
        up = "docker.compose_attached transmission /mnt/flash/apps/transmission up -d --wait"
        self.assertTrue(self.b.sys.actions()[-1].startswith(up))
        self.run_cmd("logs", "transmission", follow=True)
        self.assertTrue(self.b.sys.actions()[-1].endswith("logs --tail 200 -f"))
        self.run_cmd("down", "old")
        self.assertEqual(self.b.sys.actions()[-1], "docker.compose_attached old None down")
        self.run_cmd("update", "transmission")
        self.assertEqual(self.b.sys.actions()[-1], "docker.update_project transmission")

    def test_errors(self) -> None:
        """No app name, unknown app."""
        self.assertEqual(self.run_cmd("up"), EXIT_USAGE)
        with self.assertRaises(OmveError):
            self.run_cmd("restart", "nope")


if __name__ == "__main__":
    unittest.main()
