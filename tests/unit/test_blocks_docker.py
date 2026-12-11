"""Block docker on a fake machine (blocks/5-docker-apps.md, AC16)."""

import json
import unittest

from omve import errors as E
from omve.blocks import docker
from omve.engine.runner import EXIT_OK
from omve.errors import OmveError
from tests.unit.helpers import Bench


class DockerTest(unittest.TestCase):
    """Key, repo, daemon.json before packages, drop-in, running, checks."""

    def setUp(self) -> None:
        """L1."""
        self.b = Bench("l1")

    def test_fresh_then_nothing(self) -> None:
        """Config written before the packages; data in /var/lib/docker; drop-in waits for apps; re-run 0."""
        w = self.b.sys.world
        self.assertEqual(self.b.run([docker.BLOCK], yes=True).exit_code, EXIT_OK)
        acts = self.b.sys.actions()
        daemon = next(i for i, c in enumerate(acts) if "/etc/docker/daemon.json" in c)
        pkgs = next(i for i, c in enumerate(acts) if c.startswith("apt.install docker-ce"))
        self.assertLess(daemon, pkgs)
        cfg = json.loads(w.files[docker.DAEMON_JSON])
        self.assertEqual(cfg["data-root"], "/var/lib/docker")
        self.assertFalse(cfg["live-restore"])
        self.assertIn("RequiresMountsFor=/mnt/flash/apps\n", w.files[docker.DROPIN])
        self.assertNotIn("/mnt/bulk", w.files[docker.DROPIN])
        self.assertIn("Signed-By: /etc/apt/keyrings/docker.asc", w.files[docker.SOURCES])
        self.assertIn("docker.service", w.units)
        before = list(self.b.sys.calls)
        self.assertEqual(self.b.run([docker.BLOCK], yes=True).changes, 0)
        self.assertEqual(self.b.sys.calls, before)

    def test_bad_key_fingerprint_is_fatal(self) -> None:
        """A key with another fingerprint is never installed."""
        self.b.sys.world.docker_key_fprs = ["0" * 40]
        with self.assertRaises(OmveError) as cm:
            self.b.run([docker.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_DOCKER_KEY)
        self.assertNotIn(docker.KEY_FILE, self.b.sys.world.files)

    def test_no_apparmor_is_fatal(self) -> None:
        """AppArmor missing from Docker's security options."""
        self.b.sys.world.docker_security = '["name=seccomp,profile=builtin","name=no-new-privileges"]'
        with self.assertRaises(OmveError) as cm:
            self.b.run([docker.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_DOCKER_SECURITY)

    def test_docker_group_member_is_fatal(self) -> None:
        """Someone in the docker group."""
        self.b.sys.world.docker_group = ["sysadmin"]
        with self.assertRaises(OmveError) as cm:
            self.b.run([docker.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_DOCKER_GROUP)

    def test_config_change_restarts(self) -> None:
        """A settings change while Docker runs restarts it (with --yes)."""
        self.b.run([docker.BLOCK], yes=True)
        w = self.b.sys.world
        cfg = json.loads(w.files[docker.DAEMON_JSON])
        cfg["icc"] = True
        w.files[docker.DAEMON_JSON] = json.dumps(cfg)
        w.docker_running = 2
        self.b.run([docker.BLOCK], yes=True)
        self.assertIn("systemd.restart docker.service", self.b.sys.actions())


if __name__ == "__main__":
    unittest.main()
