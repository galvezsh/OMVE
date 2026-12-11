"""storage_map.verify: every kind of place found (change-system-disk.md, design I)."""

import unittest

from omve.storage_map import Found, classify, image_time, result, status_lines, verify, wrong_lines

DOC = {"fast_pool": "flash", "hdd_pool": "tank", "array": "vault"}
SYS = "/dev/sda"


class ClassifyTest(unittest.TestCase):
    """What holds a path."""

    def test_kinds(self) -> None:
        """zfs fast/hdd/other, mergerfs, xfs array label, system ext4, other disk, absent."""
        cases = [
            (Found("flash/apps", "zfs", "", ""), ("fast", "")),
            (Found("tank/media", "zfs", "", ""), ("hdd", "")),
            (Found("rpool/x", "zfs", "", ""), ("other:rpool/x", "")),
            (Found("vault:media", "fuse.mergerfs", "", ""), ("hdd", "")),
            (Found("/dev/sdb1", "xfs", "/dev/sdb", "vault-d1"), ("hdd", "vault-d1")),
            (Found("/dev/sdc1", "xfs", "/dev/sdc", "vault-p1"), ("hdd", "vault-p1")),
            (Found("/dev/sda2", "ext4", "/dev/sda", ""), ("system", "")),
            (Found("/dev/sdh1", "ext4", "/dev/sdh", "usbstick"), ("other:/dev/sdh1", "")),
            (Found("/dev/sdb1", "xfs", "/dev/sdb", "other-d1"), ("other:/dev/sdb1", "")),
            (None, ("absent", "")),
        ]
        for found, want in cases:
            self.assertEqual(classify(found, DOC, SYS), want, found)

    def test_no_hdd_pool(self) -> None:
        """A pool name never matches a missing hdd pool."""
        self.assertEqual(
            classify(Found("tank/x", "zfs", "", ""), {"fast_pool": "flash"}, SYS)[0], "other:tank/x"
        )


class VerifyTest(unittest.TestCase):
    """Rows and states."""

    def doc(self) -> dict:
        """A small map: two system paths, a fast path, an array path with a label."""
        return {
            **DOC,
            "items": [
                {
                    "id": "omve-state",
                    "paths": [{"path": "/etc/omve", "expect": "system"}],
                    "protection": ["image"],
                },
                {
                    "id": "apps",
                    "paths": [{"path": "/mnt/flash/apps", "expect": "fast"}],
                    "protection": ["mirror"],
                },
                {
                    "id": "backups",
                    "paths": [{"path": "/srv/d2/backups", "expect": "hdd", "label": "vault-d2"}],
                    "protection": ["parity1"],
                },
                {
                    "id": "system-image",
                    "paths": [{"path": "/srv/d2/backups/omvbackup", "expect": "hdd"}],
                    "protection": [],
                },
            ],
        }

    def test_states(self) -> None:
        """ok, wrong (other place), wrong (label mismatch), absent."""
        places = {
            "/etc/omve": Found("/dev/sda2", "ext4", "/dev/sda", ""),
            "/mnt/flash/apps": Found("/dev/sda2", "ext4", "/dev/sda", ""),  # pool not mounted
            "/srv/d2/backups": Found("/dev/sdb1", "xfs", "/dev/sdb", "vault-d1"),  # another disk
        }
        rows = verify(self.doc(), places.get, SYS)
        self.assertEqual(
            [(r["id"], r["found"], r["state"]) for r in rows],
            [
                ("omve-state", "system", "ok"),
                ("apps", "system", "wrong"),
                ("backups", "hdd", "wrong"),
                ("system-image", "absent", "absent"),
            ],
        )
        lines = wrong_lines(rows)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("apps: /mnt/flash/apps"))
        out = result(rows, 5, "nightly")
        self.assertEqual((out["checked"], out["by"], len(out["items"])), (5, "nightly", 4))

    def test_label_match_is_ok(self) -> None:
        """The wanted label on the wanted tier."""
        places = {"/srv/d2/backups": Found("/dev/sdb1", "xfs", "/dev/sdb", "vault-d2")}
        rows = verify(self.doc(), places.get, SYS)
        self.assertEqual(next(r for r in rows if r["id"] == "backups")["state"], "ok")


class StatusTest(unittest.TestCase):
    """`omve status` lines."""

    def test_lines_and_last_copies(self) -> None:
        """One line per path with its state; last copies only for what is on."""
        doc = {"items": [{"id": "apps", "paths": [], "protection": ["mirror", "borg"]}]}
        rows = [
            {"id": "apps", "path": "/a", "expect": "fast", "found": "system", "label": "", "state": "wrong"}
        ]
        night = {"backup": {"enabled": True, "last_ok": 0}, "parity": {"enabled": False}}
        lines = status_lines(doc, rows, night, 0)
        self.assertEqual([s for s, _ in lines], ["wrong", "info"])
        self.assertIn("mirror, borg", lines[0][1])
        self.assertIn("borg never", lines[1][1])
        self.assertNotIn("parity", lines[1][1])

    def test_image_time(self) -> None:
        """Newest backup-omv-* name wins; other names ignored."""
        names = ["backup-omv-2026-12-06_05-00-01.fsa", "backup-omv-2026-12-13_05-00-02.fsa", "x.txt"]
        self.assertGreater(image_time(names), image_time(names[:1]))
        self.assertEqual(image_time(["x"]), 0)


if __name__ == "__main__":
    unittest.main()
