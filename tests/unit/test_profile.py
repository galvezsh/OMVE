"""profile: load (permissions, strict YAML), schema, cross rules, secrets, keys, model (AC1-AC3)."""

import base64
import dataclasses
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from omve import errors
from omve.errors import ProfileError
from omve.profile import keys, load
from omve.profile import secrets as secretsfile
from omve.profile.model import effective
from omve.profile.validate import load_profile
from omve.redact import clear_secrets, redact

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "profiles"
EXAMPLE = Path(__file__).resolve().parents[2] / "profiles" / "example"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMV6vVrZNfBvjC2K2ysFYQ8rC1d/xNWKZoeDJaiXvsTe sysadmin@example"


class Tmp(unittest.TestCase):
    """A temp dir and helpers to build profiles in it with safe modes."""

    def setUp(self) -> None:
        """Temp dir."""
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        """Remove it; forget secrets."""
        self.tmp.cleanup()
        clear_secrets()

    def profile(self, base: str = "l1", over: str | None = None) -> Path:
        """Copy a fixture (plus an overlay) and set safe modes like on the server."""
        dest = self.dir / "profile"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(FIXTURES / base, dest)
        if over:
            shutil.copytree(FIXTURES / over, dest, dirs_exist_ok=True)
        return self.safe_modes(dest)

    @staticmethod
    def safe_modes(dest: Path) -> Path:
        """Folders 0700, files 0644, secrets.env 0600."""
        for path in [dest, *dest.rglob("*")]:
            os.chmod(path, 0o700 if path.is_dir() else 0o644)
        if (dest / "secrets.env").exists():
            os.chmod(dest / "secrets.env", 0o600)
        return dest

    def problems(self, path: Path) -> list[tuple[str, str, str]]:
        """(file, key, code) of every problem of a profile that must fail."""
        with self.assertRaises(ProfileError) as cm:
            load_profile(path)
        self.assertEqual(cm.exception.code, errors.E_PROFILE)
        return [(p.file, p.key, p.code) for p in cm.exception.problems]


class FixturesTest(Tmp):
    """The valid layouts and the bad-* fixtures."""

    def test_layouts_load(self) -> None:
        """l1, l2, l3 are valid; defaults are filled; the model is frozen."""
        p1 = load_profile(self.profile("l1"))
        self.assertEqual(p1.server.ssh.port, 22)
        self.assertEqual(p1.storage.fast.mountpoint, "/mnt/flash")
        self.assertEqual(p1.storage.hdd.mountpoint, "/mnt/bulk")
        self.assertEqual(p1.storage.backups.disk, "ata-DISK_A2")
        self.assertEqual(p1.server.mail.user, "you@example.com")
        self.assertIs(p1.server.system.writecache, False)
        self.assertEqual(p1.storage.folders[0].owner.mode, "2770")
        self.assertEqual(p1.storage.folders[0].backup, False)
        app = p1.apps[0]
        self.assertEqual(
            (app.name, app.account.uid, app.folders[0].owner), ("transmission", 2101, "omve-transmission")
        )
        self.assertEqual(app.secret_key("WEB_PASS"), "TRANSMISSION_WEB_PASS")
        self.assertEqual(dict(app.env)["WEB_PORT"], 9091)
        self.assertIn("services", app.compose)
        self.assertEqual(p1.keys, (KEY,))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            p1.server.ssh.port = 2222  # type: ignore[misc]
        p2 = load_profile(self.profile("l2"))
        self.assertEqual((p2.storage.hdd.type, p2.storage.hdd.vdevs[0].type), ("zfs", "mirror"))
        self.assertEqual(p2.storage.backups.on, "hdd")
        self.assertEqual(dict(p2.storage.folders[0].zfs), {"recordsize": "1M"})
        self.assertIsNone(p2.server.mail)
        p3 = load_profile(self.profile("l3"))
        self.assertIsNone(p3.storage.hdd)
        self.assertEqual((p3.storage.backups.on, p3.storage.folders[0].on), ("fast", "fast"))
        self.assertTrue(p3.storage.folders[0].backup)

    def test_bad_fixtures(self) -> None:
        """Each bad-* fixture gives exactly its one problem (AC1)."""
        expected = {
            "bad-yaml": ("server.yaml", "line 2", errors.E_PROFILE_YAML),
            "bad-unknown": ("storage.yaml", "fast.mountpont", errors.E_PROFILE_UNKNOWN),
            "bad-missing": ("server.yaml", "smb", errors.E_PROFILE_MISSING),
            "bad-value": ("server.yaml", "ssh.port", errors.E_PROFILE_VALUE),
            "bad-bool": ("server.yaml", "features.vms", errors.E_PROFILE_VALUE),
            "bad-dup": ("storage.yaml", "hdd.parity", errors.E_PROFILE_DUP),
            "bad-dupkey": ("server.yaml", "admin", errors.E_PROFILE_DUP),
            "bad-reserved": ("storage.yaml", "folders[1].path", errors.E_PROFILE_RESERVED),
            "bad-secret": ("secrets.env", "BACKUP_PASSPHRASE", errors.E_SECRET_MISSING),
            "bad-overlap": ("storage.yaml", "hdd.mountpoint", errors.E_STORAGE_OVERLAP),
            "bad-app": ("apps/transmission/app.yaml", "account.uid", errors.E_PROFILE_DUP),
            "bad-key": ("keys/admin.pub", "line 1", errors.E_PROFILE_VALUE),
        }
        found = sorted(p.name for p in FIXTURES.iterdir() if p.name.startswith("bad-"))
        self.assertEqual(found, sorted(expected))
        for name, want in expected.items():
            with self.subTest(name=name):
                self.assertEqual(self.problems(self.profile("l1", name)), [want])

    def test_all_problems_listed(self) -> None:
        """Several problems in several files are all reported at once."""
        path = self.profile("l1", "bad-value")
        shutil.copytree(FIXTURES / "bad-dup", path, dirs_exist_ok=True)
        (path / "secrets.env").write_text("ADMIN_PASSWORD=short1\n")
        self.safe_modes(path)
        codes = {(f, k, c) for f, k, c in self.problems(path)}
        self.assertTrue(
            {
                ("server.yaml", "ssh.port", errors.E_PROFILE_VALUE),
                ("storage.yaml", "hdd.parity", errors.E_PROFILE_DUP),
                ("secrets.env", "ADMIN_PASSWORD", errors.E_PROFILE_VALUE),
                ("secrets.env", "MAIL_PASSWORD", errors.E_SECRET_MISSING),
            }
            <= codes
        )


class ExampleTest(Tmp):
    """profiles/example/."""

    def test_example_loads_and_shows_the_defaults(self) -> None:
        """With a key and secrets.env it is valid; its written values equal the defaults."""
        path = self.dir / "example"
        shutil.copytree(EXAMPLE, path)
        (path / "keys" / "admin.pub").write_text(KEY + "\n")
        shutil.copy(path / "secrets.env.example", path / "secrets.env")
        example = effective(load_profile(self.safe_modes(path)))
        (path / "server.yaml").write_text(
            "admin: {user: sysadmin}\nsmb: {user: smbuser}\nmail: {to: you@example.com}\n"
        )
        self.assertEqual(effective(load_profile(path))["server"], example["server"])


class PermissionsTest(Tmp):
    """Safety checks before reading (AC2)."""

    def test_group_writable_and_secret_mode(self) -> None:
        """Group-writable entries and a readable secrets.env stop the load before any YAML is read."""
        path = self.profile("l1", "bad-yaml")
        os.chmod(path / "server.yaml", 0o664)
        os.chmod(path / "apps", 0o777)
        os.chmod(path / "secrets.env", 0o640)
        got = self.problems(path)
        self.assertEqual(
            sorted(got),
            [
                ("apps", "", errors.E_PROFILE_PERM),
                ("secrets.env", "", errors.E_PROFILE_PERM),
                ("server.yaml", "", errors.E_PROFILE_PERM),
            ],
        )

    def test_secret_mode_0400_ok(self) -> None:
        """0400 is fine for secrets.env."""
        path = self.profile("l1")
        os.chmod(path / "secrets.env", 0o400)
        load_profile(path)

    def test_symlink_refused(self) -> None:
        """A link anywhere in the profile is refused."""
        path = self.profile("l1")
        (path / "keys" / "other.pub").symlink_to(path / "keys" / "admin.pub")
        self.assertEqual(self.problems(path), [("keys/other.pub", "", errors.E_PROFILE_PERM)])

    def test_owner(self) -> None:
        """Entries owned by someone other than root or the current user are refused."""
        path = self.profile("l1")
        other = os.getuid() + 1
        got = load.check_permissions(path, uid=other)
        if os.getuid() != 0:
            self.assertTrue(got and all(p.code == errors.E_PROFILE_PERM for p in got))

    def test_missing_folder(self) -> None:
        """No folder: E-PROFILE-MISSING."""
        self.assertEqual(self.problems(self.dir / "nope")[0][2], errors.E_PROFILE_MISSING)


class YamlTest(unittest.TestCase):
    """The strict YAML loader."""

    def parse(self, text: str):
        """Parse or return the problems."""
        problems: list = []
        data = load.parse_yaml("x.yaml", text, problems)
        return data if data is not None else [(p.key, p.code) for p in problems]

    def test_no_yaml11_surprises(self) -> None:
        """on/yes stay text, 0700 and 01:30 stay text, true/false and plain ints are typed."""
        self.assertEqual(
            self.parse("on: hdd\na: yes\nb: 0700\nc: 01:30\nd: true\ne: False\nf: 42\ng: 2770\nh: -1\n"),
            {
                "on": "hdd",
                "a": "yes",
                "b": "0700",
                "c": "01:30",
                "d": True,
                "e": False,
                "f": 42,
                "g": 2770,
                "h": -1,
            },
        )

    def test_errors(self) -> None:
        """Duplicate key, broken YAML, not a mapping; empty file = empty mapping."""
        self.assertEqual(self.parse("a: 1\nb: 2\na: 3\n"), [("a", errors.E_PROFILE_DUP)])
        self.assertEqual(self.parse("a: [1\n")[0][1], errors.E_PROFILE_YAML)
        self.assertEqual(self.parse("- a\n- b\n"), [("", errors.E_PROFILE_YAML)])
        self.assertEqual(self.parse(""), {})


class SchemaTest(Tmp):
    """Rules seen through whole profiles."""

    def write(self, path: Path, name: str, text: str) -> None:
        """Replace one file of the profile."""
        (path / name).write_text(text)
        os.chmod(path / name, 0o600 if name == "secrets.env" else 0o644)

    def storage(self, text: str) -> list[tuple[str, str, str]]:
        """Problems of l3 with this storage.yaml."""
        path = self.profile("l3")
        self.write(path, "storage.yaml", text)
        return self.problems(path)

    def test_vdevs(self) -> None:
        """Too few disks, later-only vdev types, unknown types."""
        self.assertEqual(
            self.storage("fast: {pool: f, vdevs: [{mirror: [nvme-A]}]}\n"),
            [("storage.yaml", "fast.vdevs[0].mirror", errors.E_PROFILE_VALUE)],
        )
        self.assertEqual(
            self.storage("fast: {pool: f, vdevs: [{stripe: [a]}, {cache: [b]}]}\n"),
            [("storage.yaml", "fast.vdevs[1].cache", errors.E_PROFILE_VALUE)],
        )
        self.assertEqual(
            self.storage("fast: {pool: f, vdevs: [{raid5: [a, b, c]}]}\n"),
            [("storage.yaml", "fast.vdevs[0].raid5", errors.E_PROFILE_UNKNOWN)],
        )

    def test_mounts(self) -> None:
        """System directories and '..' are refused."""
        for mnt in ("/var", "/", "/mnt/../etc", "/home"):
            with self.subTest(mnt=mnt):
                self.assertEqual(
                    self.storage(f"fast: {{pool: f, mountpoint: '{mnt}', vdevs: [{{stripe: [a]}}]}}\n"),
                    [("storage.yaml", "fast.mountpoint", errors.E_PROFILE_VALUE)],
                )

    def test_folder_rules(self) -> None:
        """No hdd: on hdd refused; '..' refused; duplicate path; share 'backups' reserved."""
        got = self.storage(
            "fast: {pool: f, vdevs: [{stripe: [a]}]}\n"
            "folders:\n"
            "  - {path: a, on: hdd}\n"
            "  - {path: b/../c}\n"
            "  - {path: d, share: {name: backups}}\n"
            "  - {path: d}\n"
        )
        self.assertEqual(
            sorted(got),
            sorted(
                [
                    ("storage.yaml", "folders[0].on", errors.E_PROFILE_VALUE),
                    ("storage.yaml", "folders[1].path", errors.E_PROFILE_VALUE),
                    ("storage.yaml", "folders[2].share.name", errors.E_PROFILE_RESERVED),
                    ("storage.yaml", "folders[3].path", errors.E_PROFILE_DUP),
                ]
            ),
        )

    def test_array_only_options(self) -> None:
        """Snapshots on an array folder, backups.disk not a data disk, keys of the other hdd type."""
        path = self.profile("l1")
        text = (FIXTURES / "l1" / "storage.yaml").read_text()
        text = text.replace("  disk: ata-DISK_A2", "  disk: ata-DISK_B1").replace(
            "    share: {name: media, smb: true}",
            "    share: {name: media, smb: true}\n    snapshots: {daily: 7}",
        )
        text = text.replace("  parity: [ata-DISK_B1]", "  parity: [ata-DISK_B1]\n  import: false")
        self.write(path, "storage.yaml", text)
        self.assertEqual(
            sorted(self.problems(path)),
            sorted(
                [
                    ("storage.yaml", "backups.disk", errors.E_PROFILE_VALUE),
                    ("storage.yaml", "folders[0].snapshots", errors.E_PROFILE_VALUE),
                    ("storage.yaml", "hdd.import", errors.E_PROFILE_UNKNOWN),
                ]
            ),
        )

    def test_backup_on_fast_with_backup_feature(self) -> None:
        """backups on the fast tier while features.backup is on: refused."""
        path = self.profile("l3")
        self.write(path, "server.yaml", "admin: {user: sysadmin}\nsmb: {user: smbuser}\n")
        self.write(path, "secrets.env", "BACKUP_PASSPHRASE=a long enough passphrase\n")
        self.assertEqual(self.problems(path), [("storage.yaml", "backups.on", errors.E_PROFILE_VALUE)])

    def test_server_rules(self) -> None:
        """Same user twice, same uid, reserved names, short passphrase, time not quoted."""
        path = self.profile("l2")
        self.write(
            path, "server.yaml", "admin: {user: root}\nsmb: {user: root, uid: 1000}\nbackup: {time: 90}\n"
        )
        self.write(path, "secrets.env", "BACKUP_PASSPHRASE=short\n")
        self.assertEqual(
            sorted(self.problems(path)),
            sorted(
                [
                    ("server.yaml", "admin.user", errors.E_PROFILE_RESERVED),
                    ("server.yaml", "smb.user", errors.E_PROFILE_RESERVED),
                    ("server.yaml", "smb.user", errors.E_PROFILE_VALUE),
                    ("server.yaml", "smb.uid", errors.E_PROFILE_DUP),
                    ("server.yaml", "backup.time", errors.E_PROFILE_VALUE),
                    ("secrets.env", "BACKUP_PASSPHRASE", errors.E_PROFILE_VALUE),
                ]
            ),
        )

    def test_removed_keys(self) -> None:
        """docker: is gone (unknown key at docker); writecache auto is refused; default false."""
        path = self.profile("l1")
        base = "admin: {user: sysadmin}\nsmb: {user: smbuser}\n"
        self.write(path, "server.yaml", base + "docker: {data_root: fast}\nsystem: {writecache: auto}\n")
        self.assertEqual(
            sorted(self.problems(path)),
            [
                ("server.yaml", "docker", errors.E_PROFILE_UNKNOWN),
                ("server.yaml", "system.writecache", errors.E_PROFILE_VALUE),
            ],
        )
        self.write(path, "server.yaml", base)
        self.assertIs(load_profile(path).server.system.writecache, False)

    def test_app_rules(self) -> None:
        """App placeholders, owners, secrets, reserved folder, no hdd tier, compose.yml."""
        path = self.profile("l1")
        app = path / "apps" / "transmission"
        self.write(
            app,
            "app.yaml",
            "account: {name: omve-transmission, uid: 2101}\n"
            "folders: [{path: secrets}, {path: data, owner: nobody2}, {path: c, zfs: {recordsize: 1M}}]\n"
            "env: {A: '{nope}/x'}\n"
            "secrets: [MISSING_ONE]\n",
        )
        (app / "compose.yml").write_text("services: {}\n")
        os.chmod(app / "compose.yml", 0o644)
        self.assertEqual(
            sorted(self.problems(path)),
            sorted(
                [
                    ("apps/transmission/compose.yml", "", errors.E_PROFILE_VALUE),
                    ("apps/transmission/app.yaml", "folders[0].path", errors.E_PROFILE_RESERVED),
                    ("apps/transmission/app.yaml", "folders[1].owner", errors.E_PROFILE_VALUE),
                    ("apps/transmission/app.yaml", "folders[2].zfs", errors.E_PROFILE_VALUE),
                    ("apps/transmission/app.yaml", "env.A", errors.E_PROFILE_VALUE),
                    ("secrets.env", "TRANSMISSION_MISSING_ONE", errors.E_SECRET_MISSING),
                ]
            ),
        )

    def test_empty_secret(self) -> None:
        """KEY= with nothing behind counts as missing."""
        path = self.profile("l1")
        old = (path / "secrets.env").read_text()
        lines = [x for x in old.splitlines() if not x.startswith("BACKUP_PASSPHRASE")]
        self.write(path, "secrets.env", "\n".join([*lines, "BACKUP_PASSPHRASE="]))
        self.assertEqual(
            self.problems(path), [("secrets.env", "BACKUP_PASSPHRASE", errors.E_SECRET_MISSING)]
        )

    def test_app_secret_with_a_quote(self) -> None:
        """A ' cannot go into .env: said when the profile is read, not in the middle of the install."""
        path = self.profile("l1")
        name = "TRANSMISSION_WEB_PASS"
        lines = [x for x in (path / "secrets.env").read_text().splitlines() if not x.startswith(name)]
        self.write(path, "secrets.env", "\n".join([*lines, f"{name}=it's"]))
        self.assertEqual(self.problems(path), [("secrets.env", name, errors.E_PROFILE_VALUE)])

    def test_no_keys(self) -> None:
        """No keys/*.pub: E-PROFILE-MISSING (key-only SSH would lock the admin out)."""
        path = self.profile("l3")
        shutil.rmtree(path / "keys")
        self.assertEqual(self.problems(path), [("keys/", "", errors.E_PROFILE_MISSING)])

    def test_warnings(self) -> None:
        """Unknown secrets and no mail are warnings, not problems."""
        path = self.profile("l3")
        self.write(path, "secrets.env", "OTHER_THING=value-value\n")
        p = load_profile(path)
        self.assertEqual(len(p.warnings), 2)


class SecretsTest(Tmp):
    """secrets.env parsing and masking (AC2)."""

    def test_parse(self) -> None:
        """Comments, quotes, export; bad lines never show the value; values are masked from now on."""
        s, problems = secretsfile.parse(
            "# c\n\nA_PASS=one two\nexport B_PASS='q-u-o-t-e'\n"
            "lower=bad-value-1\nC_PASS=x\nC_PASS=y\nNOEQUALS\n"
        )
        self.assertEqual(dict(s), {"A_PASS": "one two", "B_PASS": "q-u-o-t-e", "C_PASS": "x"})
        self.assertEqual(
            [(p.key, p.code) for p in problems],
            [
                ("line 5", errors.E_PROFILE_VALUE),
                ("C_PASS", errors.E_PROFILE_DUP),
                ("line 8", errors.E_PROFILE_VALUE),
            ],
        )
        self.assertNotIn("bad-value-1", " ".join(p.text for p in problems))
        self.assertEqual(redact("one two and q-u-o-t-e"), "*** and ***")
        self.assertNotIn("one two", repr(s) + str(s))

    def test_effective_hides_secrets(self) -> None:
        """omve profile shows secret names as *** and never a value (AC3)."""
        p = load_profile(self.profile("l1"))
        out = effective(p)
        self.assertEqual(out["secrets"]["BACKUP_PASSPHRASE"], "***")
        self.assertNotIn("correct horse", repr(out))
        self.assertNotIn("vdevs", out["storage"]["hdd"])
        self.assertIn("parity", out["storage"]["hdd"])


class KeysTest(unittest.TestCase):
    """SSH public keys."""

    def test_openssh(self) -> None:
        """A valid line is kept; comments and blanks skipped."""
        self.assertEqual(keys.parse("k.pub", f"# mine\n\n{KEY}\n"), ([KEY], []))

    def test_rfc4716(self) -> None:
        """An RFC4716 block becomes one OpenSSH line with its comment."""
        b64 = KEY.split()[1]
        block = (
            f'---- BEGIN SSH2 PUBLIC KEY ----\nComment: "sysadmin@example"\n{b64[:40]}\n{b64[40:]}\n'
            "---- END SSH2 PUBLIC KEY ----\n"
        )
        self.assertEqual(keys.parse("k.pub", block), ([KEY], []))

    def test_refused(self) -> None:
        """Options, unknown or old types, broken bodies, small RSA keys."""
        small = struct.pack(">I", 7) + b"ssh-rsa" + struct.pack(">I", 1) + b"\x03" + struct.pack(">I", 129)
        small += b"\x00" + b"\xff" * 128
        small_rsa = "ssh-rsa " + base64.b64encode(small).decode()
        for text in (
            f'from="10.0.0.1" {KEY}',
            "ssh-dss AAAA",
            "ssh-ed25519 !!notbase64",
            "ssh-ed25519 " + KEY.split()[1][:-8] + "AAAAAAA=",
            small_rsa,
            "ssh-rsa " + KEY.split()[1],
        ):
            with self.subTest(text=text[:30]):
                found, problems = keys.parse("k.pub", text)
                self.assertEqual((found, [p.code for p in problems]), ([], [errors.E_PROFILE_VALUE]))


if __name__ == "__main__":
    unittest.main()
