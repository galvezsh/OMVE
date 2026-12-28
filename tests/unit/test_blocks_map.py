"""Block map on a fake machine (change-system-disk.md, design I)."""

import json
import unittest

from omve import errors as E
from omve import storage_map
from omve.blocks import map as map_block
from omve.blocks import storage
from omve.engine.runner import EXIT_OK
from omve.errors import OmveError
from omve.storage_map import Found
from tests.unit.helpers import Bench

ROOT = Found("/dev/sda2", "ext4", "/dev/sda", "")


def ids(doc: dict) -> list[str]:
    """Item ids in order."""
    return [i["id"] for i in doc["items"]]


def expects(doc: dict) -> dict[str, list[str]]:
    """id -> expect of each path."""
    return {i["id"]: [p["expect"] for p in i["paths"]] for i in doc["items"]}


class ExpectedTest(unittest.TestCase):
    """The expected map of each layout."""

    def test_l1_array(self) -> None:
        """L1: everything on, array with labels; borg repo not parity-protected."""
        b = Bench("l1")
        b.sys.world.groups["omve-media"] = 2100
        b.run([storage.BLOCK], yes=True)
        doc = map_block.expected(b.ctx())
        self.assertEqual(
            ids(doc),
            [
                "system",
                "omve-state",
                "events",
                "docker",
                "borg-cache",
                "apps",
                "dumps",
                "vms",
                "folder:media",
                "folder:downloads",
                "backups",
                "borg-repo",
                "system-image",
                "snapraid-content",
            ],
        )
        ex = expects(doc)
        self.assertEqual(ex["omve-state"], ["system", "system"])
        self.assertEqual(ex["apps"], ["fast"])
        self.assertEqual(ex["folder:media"], ["hdd"])
        self.assertEqual(ex["snapraid-content"], ["system", "hdd", "hdd"])
        items = {i["id"]: i for i in doc["items"]}
        self.assertEqual(items["backups"]["paths"][0]["label"], "bulk-d2")
        self.assertEqual(items["backups"]["protection"], ["none"])  # out of the parity
        self.assertEqual(items["borg-repo"]["protection"], ["none"])
        self.assertEqual(items["apps"]["protection"], ["mirror", "borg"])
        self.assertEqual(items["omve-state"]["protection"], ["image", "borg"])
        self.assertEqual(items["docker"]["protection"], ["none"])
        self.assertEqual((doc["array"], doc["hdd_pool"], doc["fast_pool"]), ("bulk", None, "flash"))

    def test_l2_zfs(self) -> None:
        """L2: hdd ZFS pool, no vms; a fast folder is backed up."""
        doc = map_block.expected(Bench("l2").ctx())
        self.assertNotIn("vms", ids(doc))
        self.assertNotIn("snapraid-content", ids(doc))
        items = {i["id"]: i for i in doc["items"]}
        self.assertEqual(items["folder:projects"]["protection"], ["mirror", "borg"])
        self.assertEqual(items["folder:media"]["paths"][0], {"path": "/mnt/tank/media", "expect": "hdd"})
        self.assertEqual(items["backups"]["paths"][0], {"path": "/mnt/tank/backups", "expect": "hdd"})
        self.assertEqual(doc["hdd_pool"], "tank")

    def test_l3_fast_only_no_backup(self) -> None:
        """L3: stripe, no backup: no borg words, no dumps/borg items."""
        doc = map_block.expected(Bench("l3").ctx())
        self.assertNotIn("borg-repo", ids(doc))
        self.assertNotIn("dumps", ids(doc))
        self.assertNotIn("borg-cache", ids(doc))
        items = {i["id"]: i for i in doc["items"]}
        self.assertEqual(items["omve-state"]["protection"], ["image"])
        self.assertEqual(items["folder:shared"]["protection"], ["stripe"])
        self.assertEqual(expects(doc)["backups"], ["fast"])


class StepsTest(unittest.TestCase):
    """Writes the map and the result; plan warns, apply stops on a wrong place."""

    def setUp(self) -> None:
        """L3 with the fast pool in place."""
        self.b = Bench("l3")
        w = self.b.sys.world
        for path in ("/", "/etc/omve", "/var/lib/omve", "/var/lib/omve/events", "/var/lib/docker"):
            w.places[path] = ROOT
        for path in ("/mnt/flash/shared", "/mnt/flash/backups"):
            w.places[path] = Found("flash/" + path.rsplit("/", 1)[1], "zfs", "", "")

    def test_apply_writes_then_nothing(self) -> None:
        """Both files written 0600; a re-run changes nothing."""
        w = self.b.sys.world
        self.assertEqual(self.b.run([map_block.BLOCK], yes=True).exit_code, EXIT_OK)
        self.assertEqual(json.loads(w.files[storage_map.EXPECTED])["version"], 1)
        res = json.loads(w.files[storage_map.RESULT])
        self.assertEqual(res["by"], "apply")
        self.assertFalse([r for r in res["items"] if r["state"] == "wrong"])
        self.assertEqual(w.owners[storage_map.RESULT][2], 0o600)
        self.assertEqual(self.b.run([map_block.BLOCK], yes=True).changes, 0)
        self.b.sys.world.places["/mnt/flash/shared"] = None  # a result change is not a server change
        self.assertEqual(self.b.run([map_block.BLOCK], yes=True).changes, 0)
        res = json.loads(self.b.sys.world.files[storage_map.RESULT])
        self.assertIn("absent", [r["state"] for r in res["items"]])

    def test_wrong_place_plan_warns_apply_stops(self) -> None:
        """The backups folder on the system disk: plan [WARN], apply E-MAP-PLACE."""
        self.b.sys.world.places["/mnt/flash/backups"] = ROOT
        self.assertEqual(self.b.run([map_block.BLOCK], plan=True).exit_code, EXIT_OK)
        self.assertTrue([x for x in self.b.lines("[WARN]") if "backups" in x])
        with self.assertRaises(OmveError) as cm:
            self.b.run([map_block.BLOCK], yes=True)
        self.assertEqual(cm.exception.code, E.E_MAP_PLACE)
        res = json.loads(self.b.sys.world.files[storage_map.RESULT])
        self.assertIn("wrong", [r["state"] for r in res["items"]])  # recorded before stopping


if __name__ == "__main__":
    unittest.main()
