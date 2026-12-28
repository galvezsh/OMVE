"""system/files, system/omv (fake RPC client), system/apt (fake proc.run)."""

import getpass
import grp
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from omve import errors
from omve.errors import CommandError, OmveError, RpcError, Transient
from omve.redact import clear_secrets
from omve.system import apt, disks, files, omv, zfs
from omve.system.proc import Result

ME = getpass.getuser()
MYGROUP = grp.getgrgid(os.getgid()).gr_name


class FilesTest(unittest.TestCase):
    """files.py on a temp dir, owned by the current user."""

    def setUp(self) -> None:
        """Temp dir."""
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self) -> None:
        """Remove it."""
        self.tmp.cleanup()

    def write(self, path: Path, content: str, mode: int = 0o644) -> bool:
        """write_if_changed as the current user."""
        return files.write_if_changed(path, content, mode=mode, owner=ME, group=MYGROUP)

    def test_write_if_changed(self) -> None:
        """New = True; same = False; mode fixed alone = True; new content = True; no temp files left."""
        f = self.d / "a.conf"
        self.assertTrue(self.write(f, "x\n", 0o600))
        self.assertEqual((f.read_text(), stat.S_IMODE(f.stat().st_mode)), ("x\n", 0o600))
        self.assertFalse(self.write(f, "x\n", 0o600))
        os.chmod(f, 0o666)
        self.assertTrue(self.write(f, "x\n", 0o600))
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertTrue(self.write(f, "y\n", 0o600))
        self.assertEqual(f.read_text(), "y\n")
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), ["a.conf"])

    def test_symlink_replaced_not_followed(self) -> None:
        """A link in place of the file is replaced; its target is untouched."""
        target = self.d / "target"
        target.write_text("keep")
        link = self.d / "conf"
        link.symlink_to(target)
        self.assertTrue(self.write(link, "new"))
        self.assertFalse(link.is_symlink())
        self.assertEqual(target.read_text(), "keep")

    def test_json(self) -> None:
        """Sorted keys, 2-space indent, final newline; same object = no change."""
        f = self.d / "x.json"
        self.assertTrue(files.json_write_if_changed(f, {"b": 1, "a": [1]}, owner=ME, group=MYGROUP))
        self.assertEqual(f.read_text(), '{\n  "a": [\n    1\n  ],\n  "b": 1\n}\n')
        self.assertFalse(files.json_write_if_changed(f, {"a": [1], "b": 1}, owner=ME, group=MYGROUP))

    def test_ensure_dir(self) -> None:
        """Created with mode; fixed; a file in the way is E-FILE."""
        d = self.d / "x" / "y"
        self.assertTrue(files.ensure_dir(d, 0o750, ME, MYGROUP))
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o750)
        self.assertFalse(files.ensure_dir(d, 0o750, ME, MYGROUP))
        os.chmod(d, 0o777)
        self.assertTrue(files.ensure_dir(d, 0o750, ME, MYGROUP))
        (self.d / "f").write_text("")
        with self.assertRaises(OmveError) as cm:
            files.ensure_dir(self.d / "f", 0o750, ME, MYGROUP)
        self.assertEqual(cm.exception.code, errors.E_FILE)

    def test_read_text_and_unknown_owner(self) -> None:
        """Missing file = None; unknown user = E-FILE."""
        self.assertIsNone(files.read_text(self.d / "nope"))
        with self.assertRaises(OmveError) as cm:
            files.write_if_changed(self.d / "z", "", owner="omve-no-such-user")
        self.assertEqual(cm.exception.code, errors.E_FILE)


SCAN = """  pool: flash
    id: 111
 state: ONLINE
status: The pool was last accessed by another system.
config:

\tflash                 ONLINE
\t  mirror-0            ONLINE
\t    nvme-OTHER_1      ONLINE
\t    nvme-OTHER_2      ONLINE

  pool: flash
    id: 222
 state: DEGRADED
config:

\tflash                 DEGRADED
\t  mirror-0            DEGRADED
\t    nvme-OURS_1       ONLINE
\t    1234567890        UNAVAIL
"""


class ZfsTest(unittest.TestCase):
    """zfs.py: which pool is ours."""

    def test_importable_by_its_disks(self) -> None:
        """Two pools with our name: only the one on the profile's disks, by id and with -f."""
        with tempfile.TemporaryDirectory() as tmp:
            for n in ("nvme-OTHER_1", "nvme-OTHER_2", "nvme-OURS_1", "nvme-OURS_2"):
                (Path(tmp) / n).write_text("")
            result = mock.Mock(out=SCAN)
            with (
                mock.patch.object(zfs.disks_mod, "BY_ID", Path(tmp).resolve()),
                mock.patch.object(zfs.disks_mod, "parent_disk", lambda dev: dev),
                mock.patch.object(zfs.proc, "run", return_value=result) as run,
            ):
                self.assertEqual(zfs.importable("flash", ["nvme-OURS_1", "nvme-OURS_2"]), "222")
                self.assertEqual(zfs.importable("tank", ["nvme-OURS_1"]), "")
                self.assertEqual(zfs.importable("flash", ["ata-X"]), "")
                zfs.import_pool("flash", "222")
                self.assertEqual(run.call_args.args[0][:3], ["zpool", "import", "-f"])
                self.assertEqual(run.call_args.args[0][-2:], ["222", "flash"])


class DisksTest(unittest.TestCase):
    """disks.py with a fake proc.run: what runs, in which order."""

    def setUp(self) -> None:
        """Every command is noted; lsblk answers a disk with two old partitions."""
        self.ran: list[str] = []

        def run(argv, **kw) -> Result:
            """Note the command; labelclear fails (no ZFS label), as on a clean disk."""
            self.ran.append(" ".join(argv))
            rc = 1 if argv[:2] == ["zpool", "labelclear"] else 0
            if rc and kw.get("check", True):
                raise CommandError(tuple(argv), rc, "no label")
            out = "/dev/sdx\n/dev/sdx1\n/dev/sdx9\n" if argv[0] == "lsblk" else ""
            return Result(tuple(argv), rc, out, "")

        fakes = {"proc.run": run, "by_id": lambda n: "/dev/sdx", "os.path.exists": lambda p: True}
        for name, value in fakes.items():
            patch = mock.patch(f"omve.system.disks.{name}", value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_prepare_xfs_forgets_old_zfs(self) -> None:
        """R1: old ZFS labels go from the disk, its old partitions and the new one, before mkfs."""
        disks.prepare_xfs("ata-X", "bulk-p1")
        new = "/dev/disk/by-id/ata-X-part1"
        mkfs = f"mkfs.xfs -f -q -L bulk-p1 {new}"
        for dev in ("/dev/sdx9", "/dev/sdx1", "/dev/sdx", new):
            i = self.ran.index(f"zpool labelclear -f {dev}")
            self.assertEqual(self.ran[i + 1], f"wipefs -a {dev}")
        self.assertLess(self.ran.index("wipefs -a /dev/sdx"), self.ran.index("sgdisk --zap-all /dev/sdx"))
        self.assertGreater(self.ran.index(f"wipefs -a {new}"), self.ran.index("partprobe /dev/sdx"))
        self.assertLess(self.ran.index(f"wipefs -a {new}"), self.ran.index(mkfs))

    def test_wipe_every_partition(self) -> None:
        """The partitions first, the disk last."""
        disks.wipe("ata-X")
        self.assertEqual(
            [c for c in self.ran if c.startswith("wipefs")],
            ["wipefs -a /dev/sdx9", "wipefs -a /dev/sdx1", "wipefs -a /dev/sdx"],
        )


class FakeRpcError(Exception):
    """Stand-in for openmediavault.rpc.RpcException."""


class FakeRpc:
    """Answers RPCs from a script; records calls; prints like OMV does on error."""

    def __init__(self, answers: dict[tuple[str, str], object]) -> None:
        """answers: (service, method) -> value, or an exception to raise."""
        self.answers = answers
        self.calls: list[tuple[str, str, object]] = []

    def __call__(self, service: str, method: str, params: object = None) -> object:
        """The fake call."""
        self.calls.append((service, method, params))
        answer = self.answers[(service, method)]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, BaseException):
            print({"response": None, "error": str(answer)})
            raise answer
        return answer


class TreeTest(unittest.TestCase):
    """files.fix_tree on a real folder (no ACL: the owner stays)."""

    def test_modes_of_folders_and_files(self) -> None:
        """Folders take the mode, files the mode without x and setgid; the ACL goes before chmod."""
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp) / "media"
            (top / "a b").mkdir(parents=True)
            (top / "a b" / "x.mkv").write_text("1")
            files.fix_tree(top, ME, MYGROUP, 0o2770, None)
            self.assertEqual(stat.S_IMODE((top / "a b").stat().st_mode), 0o2770)
            self.assertEqual(stat.S_IMODE((top / "a b" / "x.mkv").stat().st_mode), 0o660)
        with mock.patch("omve.system.proc.run") as run:
            files.fix_tree("/x", "root", "g", 0o2770, "g")
        words = [next(w for w in ("chown", "setfacl", "chmod") if w in c.args[0]) for c in run.call_args_list]
        self.assertEqual(words, ["chown", "setfacl", "setfacl", "chmod", "chmod"])


class OmvTest(unittest.TestCase):
    """omv.py with a fake RPC client."""

    def use(self, answers: dict) -> FakeRpc:
        """Install a fake RPC client for this test."""
        fake = FakeRpc(answers)
        patcher = mock.patch.object(omv, "rpc_loader", lambda: (fake, FakeRpcError))
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def tearDown(self) -> None:
        """Forget secrets."""
        clear_secrets()

    def test_call_params_default_object(self) -> None:
        """params None is sent as {} (OMV refuses null)."""
        fake = self.use({("Config", "isDirty"): False})
        self.assertFalse(omv.is_dirty())
        self.assertEqual(fake.calls, [("Config", "isDirty", {})])

    def test_errors_classified_and_quiet(self) -> None:
        """OMV errors: RpcError; temporary ones: Transient; nothing printed on stdout."""
        self.use(
            {
                ("A", "bad"): FakeRpcError("The value is invalid"),
                ("A", "busy"): FakeRpcError("Failed to connect to monit.sock"),
                ("A", "down"): RuntimeError("Failed to connect /run/omv-engined.sock: refused"),
                ("A", "cut"): RuntimeError("Socket connection broken"),
                ("A", "slow"): TimeoutError("timed out"),
            }
        )
        with mock.patch("sys.stdout") as out:
            with self.assertRaises(RpcError) as cm:
                omv.call("A", "bad")
            self.assertNotIsInstance(cm.exception, Transient)
            self.assertEqual(cm.exception.code, errors.E_RPC)
            for method in ("busy", "down", "cut", "slow"):
                with self.subTest(method=method), self.assertRaises(Transient):
                    omv.call("A", method)
        out.write.assert_not_called()

    def test_secret_params_hidden(self) -> None:
        """secret=True keeps params and OMV's message out of the log and the error."""
        self.use({("UserMgmt", "setUser"): FakeRpcError("bad password hunter2-long")})
        with mock.patch("omve.log.write") as logw, self.assertRaises(RpcError) as cm:
            omv.call("UserMgmt", "setUser", {"password": "hunter2-long"}, secret=True)
        logged = " ".join(str(c.args[0]) for c in logw.call_args_list)
        self.assertNotIn("hunter2-long", logged + str(cm.exception))

    def test_answers_with_passwords_not_logged(self) -> None:
        """secret=True on a reader (mail settings, Borg repository): the answer is not logged."""
        self.use({("EmailNotification", "get"): {"password": "hunter2-long"}})
        done = mock.Mock(out='[{"passphrase": "hunter2-long"}]')
        run_patch = mock.patch.object(omv.proc, "run", return_value=done)
        with mock.patch("omve.log.write") as logw, run_patch as run:
            self.assertEqual(omv.call("EmailNotification", "get", secret=True)["password"], "hunter2-long")
            self.assertEqual(omv.confdb_read("x", secret=True)[0]["passphrase"], "hunter2-long")
        self.assertNotIn("hunter2-long", " ".join(str(c.args[0]) for c in logw.call_args_list))
        self.assertTrue(run.call_args.kwargs["secret"])

    def test_apply_changes(self) -> None:
        """applyChanges then isDirty false; still dirty = Transient (the runner retries)."""
        fake = self.use({("Config", "applyChanges"): None, ("Config", "isDirty"): [False, True]})
        omv.apply_changes()
        self.assertEqual(fake.calls[0], ("Config", "applyChanges", {"modules": [], "force": False}))
        with self.assertRaises(Transient):
            omv.apply_changes()

    def test_confdb_and_deploy(self) -> None:
        """confdb_read parses JSON; deploy runs omv-salt with the modules."""
        with mock.patch(
            "omve.system.proc.run", return_value=Result((), 0, json.dumps({"port": 22}), "")
        ) as run:
            self.assertEqual(omv.confdb_read("conf.service.ssh"), {"port": 22})
            self.assertEqual(run.call_args.args[0], ["omv-confdbadm", "read", "conf.service.ssh"])
            omv.confdb_read("conf.system.sharedfolder", uuid="u-1")
            self.assertEqual(run.call_args.args[0][2:4], ["--uuid", "u-1"])
            omv.deploy("ssh", "monit")
            self.assertEqual(run.call_args.args[0], ["omv-salt", "deploy", "run", "--quiet", "ssh", "monit"])


class AptTest(unittest.TestCase):
    """apt.py with a fake proc.run."""

    def fake(self, out: str = "", rc: int = 0):
        """Patch proc.run to answer out/rc."""
        patcher = mock.patch("omve.system.proc.run", return_value=Result((), rc, out, ""))
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_installed_and_version(self) -> None:
        """Only 'install ok installed' counts."""
        self.fake("install ok installed")
        self.assertTrue(apt.installed("zfsutils-linux"))
        self.fake("deinstall ok config-files")
        self.assertFalse(apt.installed("zfsutils-linux"))
        self.fake("", rc=1)
        self.assertFalse(apt.installed("nope"))
        self.fake("install ok installed\t8.8.3-1")
        self.assertEqual(apt.version("openmediavault"), "8.8.3-1")

    def test_available(self) -> None:
        """Candidate (none) or missing = not available."""
        self.fake("xz:\n  Installed: (none)\n  Candidate: 2.3.4-1\n")
        self.assertTrue(apt.available("xz"))
        self.fake("xz:\n  Installed: (none)\n  Candidate: (none)\n")
        self.assertFalse(apt.available("xz"))
        self.fake("")
        self.assertFalse(apt.available("xz"))

    def test_install_argv_and_names(self) -> None:
        """Install keeps config files; option-like or odd names are refused."""
        run = self.fake()
        apt.install("smartmontools", "zfs-dkms=2.3.4-1")
        self.assertEqual(
            run.call_args.args[0],
            [
                "apt-get",
                "install",
                "-y",
                "-o",
                "Dpkg::Options::=--force-confdef",
                "-o",
                "Dpkg::Options::=--force-confold",
                "smartmontools",
                "zfs-dkms=2.3.4-1",
            ],
        )
        for bad in ("-oAPT::x=1", "a b", "", "Pkg"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                apt.install(bad)
        with self.assertRaises(ValueError):
            apt.remove()

    def test_errors_pass_through(self) -> None:
        """A failed install raises the proc error (Transient for a lock)."""
        with (
            mock.patch("omve.system.proc.run", side_effect=Transient(CommandError(["apt-get"], 100, "lock"))),
            self.assertRaises(Transient),
        ):
            apt.install("x1")


if __name__ == "__main__":
    unittest.main()
