"""Block apps on a fake machine + every security lint rule (blocks/5-docker-apps.md, AC17)."""

import unittest
from pathlib import Path

from omve import errors as E
from omve.blocks import apps
from omve.engine.runner import EXIT_OK
from omve.errors import OmveError
from tests.unit.helpers import Bench

ROOT = Path(__file__).parents[2]
NC = {f"apps/nextcloud/{n}": (ROOT / "apps/nextcloud" / n).read_text() for n in ("app.yaml", "compose.yaml")}
NC_SECRETS = "NEXTCLOUD_DB_PASSWORD=db-secret-1\nNEXTCLOUD_REDIS_PASSWORD=redis-secret-1\n"
GOOD = {
    "image": "x/y:1",
    "restart": "unless-stopped",
    "cap_drop": ["ALL"],
    "healthcheck": {"test": ["CMD", "true"]},
    "deploy": {"resources": {"limits": {"memory": "64M", "pids": 32}}},
}


def text(b: Bench, path: str) -> str:
    """A world file as text."""
    v = b.sys.world.files[path]
    return v.decode() if isinstance(v, bytes) else v


def bench(edit: dict[str, str] | None = None) -> Bench:
    """L1 machine with Docker installed and the compose model of every app known."""
    b = Bench("l1", edit)
    w = b.sys.world
    w.pkgs.add("docker-ce")
    w.units.add("docker.service")
    for a in b.profile.apps:
        w.projects[a.name] = {"config": dict(a.compose)}
    return b


class AppsTest(unittest.TestCase):
    """Files, folders, validation, start."""

    def test_transmission_up_then_nothing(self) -> None:
        """Files and folders written, started with --wait; a re-run changes nothing."""
        b = bench()
        self.assertEqual(b.run([apps.BLOCK], yes=True).exit_code, EXIT_OK)
        w = b.sys.world
        d = "/mnt/flash/apps/transmission"
        env = text(b, f"{d}/.env")
        self.assertIn("PUID=2101\n", env)
        self.assertIn("PGID_MEDIA=2100\n", env)
        self.assertIn("DOWNLOADS=/mnt/bulk/downloads\n", env)
        self.assertIn("WEB_PASS=web-pass-12345\n", env)
        self.assertEqual(w.owners[f"{d}/.env"], ("root", "root", 0o600))
        self.assertIn(f"{d}/compose.yaml", w.files)
        self.assertEqual(w.owners[f"{d}/config"], ("omve-transmission", "omve-transmission", 0o750))
        self.assertTrue(any("compose transmission" in c and " up " in c for c in b.sys.actions()))
        before = list(b.sys.calls)
        self.assertEqual(b.run([apps.BLOCK], yes=True).changes, 0)
        self.assertEqual(b.sys.calls, before)

    def test_changed_setting_restarts_only_that_app(self) -> None:
        """A changed env value runs compose up again."""
        b = bench()
        b.run([apps.BLOCK], yes=True)
        yml = (ROOT / "tests/fixtures/profiles/l1/apps/transmission/app.yaml").read_text()
        b2 = bench({"apps/transmission/app.yaml": yml.replace("9091", "9092")})
        b2.sys, b2.state = b.sys, b.state
        b2.run([apps.BLOCK], yes=True)
        self.assertIn("WEB_PORT=9092\n", text(b, "/mnt/flash/apps/transmission/.env"))

    def test_stopped_container_is_started(self) -> None:
        """A container that stopped is started again."""
        b = bench()
        b.run([apps.BLOCK], yes=True)
        b.sys.world.projects["transmission"]["containers"][0]["state"] = "exited"
        self.assertEqual(b.run([apps.BLOCK], yes=True).changes, 1)

    def test_nextcloud_secret_files_and_extra_accounts(self) -> None:
        """Secret files 0444 in a 0700 root folder, never in .env; PUID_DB/PUID_REDIS set."""
        secrets = (ROOT / "tests/fixtures/profiles/l1/secrets.env").read_text() + NC_SECRETS
        b = bench(NC | {"secrets.env": secrets})
        b.sys.world.groups["omve-media"] = 2100
        b.run([apps.BLOCK], yes=True)
        w = b.sys.world
        d = "/mnt/flash/apps/nextcloud"
        self.assertEqual(w.files[f"{d}/secrets/db_password"], b"db-secret-1")
        self.assertEqual(w.owners[f"{d}/secrets/db_password"], ("root", "root", 0o444))
        self.assertEqual(w.owners[f"{d}/secrets"], ("root", "root", 0o700))
        env = text(b, f"{d}/.env")
        self.assertNotIn("db-secret-1", env)
        self.assertIn("PUID_DB=2002\n", env)
        self.assertIn("PUID_REDIS=2003\n", env)
        self.assertEqual(w.owners[f"{d}/db"], ("omve-nextcloud-db", "omve-nextcloud-db", 0o700))

    def test_value_with_dollar_stays_literal(self) -> None:
        """Secrets with $ are single-quoted (compose would expand ${...})."""
        secrets = (ROOT / "tests/fixtures/profiles/l1/secrets.env").read_text()
        b = bench({"secrets.env": secrets.replace("web-pass-12345", "pa$$word-x1")})
        b.run([apps.BLOCK], yes=True)
        self.assertIn("WEB_PASS='pa$$word-x1'\n", text(b, "/mnt/flash/apps/transmission/.env"))

    def test_leftover_project_is_only_warned(self) -> None:
        """An app gone from the profile: warning, nothing removed."""
        b = bench()
        b.sys.world.projects["old"] = {"containers": [{"service": "x", "state": "running", "health": ""}]}
        b.run([apps.BLOCK], yes=True)
        self.assertTrue(any("old is still deployed" in ln for ln in b.lines("[WARN]")))
        self.assertFalse(b.sys.actions("docker.compose old"))


class LintTest(unittest.TestCase):
    """Every refused rule and the warnings."""

    def setUp(self) -> None:
        """The fixture's transmission app as the app under test."""
        self.app = Bench("l1").profile.apps[0]

    def codes(self, **svc) -> list[str]:
        """Codes refused for one service."""
        return [c for c, _ in apps.lint(self.app, {"services": {"s": GOOD | svc}})[0]]

    def test_good_service_passes(self) -> None:
        """No errors, no warnings."""
        self.assertEqual(apps.lint(self.app, {"services": {"s": GOOD}}), ([], []))

    def test_refused(self) -> None:
        """One code per rule, long and short syntax."""
        self.assertEqual(self.codes(volumes=["/var/run/docker.sock:/var/run/docker.sock"]), [E.E_APP_SOCK])
        self.assertEqual(self.codes(volumes=[{"type": "bind", "source": "/run/docker.sock"}]), [E.E_APP_SOCK])
        self.assertEqual(self.codes(privileged=True), [E.E_APP_PRIV])
        for k in ("network_mode", "pid", "ipc", "userns_mode"):
            self.assertEqual(self.codes(**{k: "host"}), [E.E_APP_HOST], k)
        self.assertEqual(self.codes(devices=["/dev/sda:/dev/sda"]), [E.E_APP_DEVICE])
        self.assertEqual(self.codes(devices=[{"source": "/dev/sda", "target": "/dev/sda"}]), [E.E_APP_DEVICE])
        for cap in ("SYS_ADMIN", "SYS_MODULE", "SYS_PTRACE", "SYS_RAWIO", "ALL", "cap_sys_admin"):
            self.assertEqual(self.codes(cap_add=[cap]), [E.E_APP_CAP], cap)
        for opt in ("apparmor:unconfined", "seccomp=unconfined", "no-new-privileges:false"):
            self.assertEqual(self.codes(security_opt=[opt]), [E.E_APP_UNCONFINED], opt)

    def test_host_folders_and_more_refused(self) -> None:
        """Parents of the Docker socket, system folders, device rules, uts/cgroup host, new caps."""
        for src in ("/", "/run", "/var/run/", "/etc", "/var/lib/docker"):
            self.assertEqual(self.codes(volumes=[f"{src}:/host"]), [E.E_APP_HOST], src)
        self.assertEqual(self.codes(volumes=["/run/containerd/containerd.sock:/c.sock"]), [E.E_APP_SOCK])
        self.assertEqual(self.codes(volumes=["/etc/localtime:/etc/localtime:ro"]), [])
        self.assertEqual(self.codes(device_cgroup_rules=["c *:* rmw"]), [E.E_APP_DEVICE])
        for k in ("uts", "cgroup"):
            self.assertEqual(self.codes(**{k: "host"}), [E.E_APP_HOST], k)
        for cap in ("DAC_READ_SEARCH", "BPF"):
            self.assertEqual(self.codes(cap_add=[cap]), [E.E_APP_CAP], cap)
        model = {
            "services": {"s": GOOD},
            "volumes": {"v": {"driver_opts": {"type": "none", "o": "bind", "device": "/var/run"}}},
        }
        self.assertEqual([c for c, _ in apps.lint(self.app, model)[0]], [E.E_APP_HOST])

    def test_allowed_by_app_yaml(self) -> None:
        """Devices listed in app.yaml and privileged: true are accepted."""
        from dataclasses import replace

        app = replace(self.app, devices=("/dev/dri",), privileged=True)
        svc = GOOD | {"devices": ["/dev/dri:/dev/dri"], "privileged": True}
        self.assertEqual(apps.lint(app, {"services": {"s": svc}})[0], [])

    def test_warnings(self) -> None:
        """Missing hardening is warned, not refused."""
        _, warns = apps.lint(self.app, {"services": {"s": {"image": "postgres"}}})
        text = " ".join(warns)
        for part in ("cap_drop", "healthcheck", "memory or pids", "restart", "latest"):
            self.assertIn(part, text)
        _, warns = apps.lint(self.app, {"services": {"s": GOOD | {"image": "postgres:17-alpine"}}})
        self.assertEqual(warns, [])

    def test_lint_stops_the_run(self) -> None:
        """A refused rule in the app's compose model is Fatal before anything starts."""
        b = bench()
        b.sys.world.projects["transmission"]["config"] = {"services": {"s": GOOD | {"privileged": True}}}
        b.sys.world.files["/mnt/flash/apps/transmission/.env"] = "x"
        with self.assertRaises(OmveError) as cm:
            b.run([apps.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_APP_PRIV)
        self.assertFalse(b.sys.actions("docker.compose"))


class UnsetVarsTest(unittest.TestCase):
    """Variables compose.yaml uses that .env never sets."""

    def test_unset_without_default_is_found(self) -> None:
        """${X} and $X count; defaults, $$ and known names do not."""
        compose = {
            "services": {
                "s": {
                    "environment": {
                        "A": "${PIHOLE_UID}",
                        "B": "$OTHER",
                        "C": "${D:-1}",
                        "E": "$$NOT",
                        "F": "${PUID}",
                        "G": "${H-x}",
                    }
                }
            }
        }
        self.assertEqual(apps.unset_vars(compose, {"PUID"}), ["OTHER", "PIHOLE_UID"])

    def test_templates_have_none(self) -> None:
        """Every app template only uses names its .env sets (checked on the l1 fixture's app)."""
        b = Bench("l1")
        app = b.profile.apps[0]
        self.assertEqual(
            apps.unset_vars(dict(app.compose), {k for k, _ in apps.env_values(b.ctx(), app)}), []
        )


if __name__ == "__main__":
    unittest.main()
