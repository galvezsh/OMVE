"""Block access on a fake machine after base (blocks/2-access.md)."""

import unittest

from omve import errors as E
from omve.blocks import access
from omve.engine.runner import EXIT_OK
from omve.errors import OmveError
from tests.unit.helpers import Bench

PAM = (
    "auth required pam_faillock.so preauth deny=3 unlock_time=0\n"
    "auth [default=die] pam_faillock.so authfail deny=3 unlock_time=0 fail_interval=900\n"
)
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl admin@laptop"


class AccessTest(unittest.TestCase):
    """Accounts, lockouts, SSH with the key confirmation, banner."""

    def setUp(self) -> None:
        """L1 profile; OMV's files as on a fresh install."""
        self.b = Bench("l1")
        w = self.b.sys.world
        w.files[access.PAM_AUTH] = PAM
        w.files[access.OMV_DEFAULTS] = "OMV_WEBGUI_PORT=80\n"
        w.files["/etc/default/locale"] = 'LANG="es_ES.UTF-8"\n'

    def test_apply_confirmed_then_nothing(self) -> None:
        """With --confirm-ssh-keys passwords go off in the same run; a re-run changes nothing."""
        w = self.b.sys.world
        out = self.b.run([access.BLOCK], yes=True, confirm_ssh_keys=True)
        self.assertEqual(out.exit_code, EXIT_OK)
        self.assertEqual(w.groups["omve-media"], 2100)
        svc = w.users["omve-transmission"]
        self.assertEqual(
            (svc["uid"], svc["gid"], svc["shell"], svc["locked"]), (2101, 2101, access.NOLOGIN, True)
        )
        self.assertIn("omve-media", svc["groups"])
        admin = w.users["sysadmin"]
        self.assertTrue(set(access.ADMIN_GROUPS) <= admin["groups"])
        self.assertEqual(w.homes["/home/sysadmin"], 0o700)
        self.assertTrue(w.samba["sysadmin"])
        self.assertTrue(w.users["admin"]["locked"])
        self.assertIn("unlock_time=300 fail_interval=300", w.files[access.PAM_AUTH])
        self.assertEqual(w.samba_policy["bad lockout attempt"], 3)
        self.assertFalse(w.ssh_applied["passwordauthentication"])
        self.assertIn("AuthenticationMethods publickey", w.ssh_applied["extraoptions"])
        self.assertEqual(len(admin["keys"]), len(self.b.profile.keys))
        self.assertIn('"key": "Equipo   "', w.files[access.FASTFETCH])
        self.assertIn('"sysadmin"', w.files[access.HOOK])
        self.assertEqual(w.files[access.LANGUAGE_FILE], "es\n")
        before = list(self.b.sys.calls)
        self.assertEqual(self.b.run([access.BLOCK], yes=True).changes, 0)
        self.assertEqual(self.b.sys.calls, before)

    def test_not_confirmed_keeps_passwords(self) -> None:
        """No terminal and no flag: passwords stay on, with a warning; later confirmation turns them off."""
        self.b.run([access.BLOCK], yes=True)
        self.assertTrue(self.b.sys.world.ssh_applied["passwordauthentication"])
        self.assertTrue(any("passwords stay on" in ln for ln in self.b.lines("[WARN]")))
        self.b.run([access.BLOCK], yes=True, confirm_ssh_keys=True)
        self.assertFalse(self.b.sys.world.ssh_applied["passwordauthentication"])

    def test_existing_admin_keeps_web_keys(self) -> None:
        """Keys added in the web UI stay; profile keys are added once."""
        w = self.b.sys.world
        w.users["sysadmin"] = {
            "uid": 1000,
            "gid": 100,
            "shell": "/bin/bash",
            "groups": {"sudo"},
            "locked": False,
            "keys": [KEY],
        }
        self.b.run([access.BLOCK], yes=True, confirm_ssh_keys=True)
        self.assertEqual(w.users["sysadmin"]["keys"][0], KEY)
        self.assertEqual(len(w.users["sysadmin"]["keys"]), 1 + len(self.b.profile.keys))

    def test_id_conflict_changes_nothing(self) -> None:
        """A uid owned by another name stops before any change."""
        self.b.sys.world.users["olduser"] = {
            "uid": 2101,
            "gid": 2101,
            "shell": "/bin/sh",
            "groups": set(),
            "locked": False,
        }
        with self.assertRaises(OmveError) as cm:
            self.b.run([access.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ID_CONFLICT)
        self.assertEqual(self.b.sys.actions(), [])

    def test_sudo_and_admin_groups_are_fatal(self) -> None:
        """NOPASSWD rules and root-like groups stop the run."""
        self.b.sys.world.nopasswd = ["/etc/sudoers.d/x: sysadmin ALL=(ALL) NOPASSWD: ALL"]
        with self.assertRaises(OmveError) as cm:
            self.b.run([access.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_SUDO_NOPASSWD)
        self.b.sys.world.nopasswd = []
        self.b.sys.world.users["sysadmin"]["groups"].add("docker")
        with self.assertRaises(OmveError) as cm:
            self.b.run([access.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_ADMIN_GROUPS)

    def test_no_samba_and_no_pam_warn(self) -> None:
        """Samba missing and OMV without pam_faillock: warnings, no failure."""
        w = self.b.sys.world
        w.samba_policy = None
        del w.files[access.PAM_AUTH]
        self.assertEqual(self.b.run([access.BLOCK], yes=True, confirm_ssh_keys=True).exit_code, EXIT_OK)
        warns = self.b.lines("[WARN]")
        self.assertIn("Samba is not installed: no Samba lockout", warns)

    def test_key_body_formats(self) -> None:
        """RFC4716 and OpenSSH spellings of a key have the same body."""
        body = KEY.split()[1]
        head = '---- BEGIN SSH2 PUBLIC KEY ----\nComment: "x"\n'
        rfc = f"{head}{body[:40]}\n{body[40:]}\n---- END SSH2 PUBLIC KEY ----"
        self.assertEqual(access.key_body(rfc), body)
        self.assertEqual(access.key_body(KEY), body)

    def test_fastfetch_words(self) -> None:
        """Keys padded to 9, rules 44 wide, unknown language -> English."""
        out = access.fastfetch_config('"@HW@" "@UP@" "@RAM@"', "it")
        self.assertIn('"Acceso da"', out)
        self.assertIn('"── Hardware ' + "─" * 32 + '"', out)
        self.assertEqual(len("── Hardware " + "─" * 32), 44)


if __name__ == "__main__":
    unittest.main()


class DefaultsBlockTest(unittest.TestCase):
    """OMVE's sshd lines in /etc/default/openmediavault."""

    def test_block_followed_by_plugin_lines_is_kept(self) -> None:
        """A plugin appending after the block does not make it move (re-run = 0 changes)."""
        from omve.blocks import access

        text = 'A="1"\n' + access.SSHD_BLOCK + 'OMV_PLUGIN="x"\n'
        self.assertEqual(access._defaults_wanted(text), text)

    def test_stale_block_is_replaced(self) -> None:
        """An old OMVE block is removed and the current one appended."""
        from omve.blocks import access

        text = 'A="1"\n# >>> omve\nOMV_SSHD_X11FORWARDING="yes"\n# <<< omve\nB="2"\n'
        self.assertEqual(access._defaults_wanted(text), 'A="1"\nB="2"\n' + access.SSHD_BLOCK)
