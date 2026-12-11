"""Storage map: where each thing should live and where it really is (change-system-disk.md, I).

Pure code (no subprocess): the map block, the nightly job and `omve status` give it a `place_of`
function that asks the machine. The expected map (/etc/omve/storage-map.json) is written by the
`map` block; the result (/var/lib/omve/storage-map.json) by whoever verified last.
"""

import re
import time
from collections.abc import Callable
from typing import NamedTuple

EXPECTED = "/etc/omve/storage-map.json"
RESULT = "/var/lib/omve/storage-map.json"
VERSION = 1


class Found(NamedTuple):
    """What holds a path: findmnt SOURCE and FSTYPE, the whole disk under SOURCE ("" when none:
    ZFS, MergerFS) and SOURCE's filesystem label ("" when none)."""

    source: str
    fstype: str
    disk: str
    label: str


PlaceOf = Callable[[str], Found | None]


def classify(found: Found | None, doc: dict, system_disk: str) -> tuple[str, str]:
    """(found kind, label): absent, fast, hdd, system or other:<source>."""
    if found is None:
        return "absent", ""
    if found.fstype == "zfs":
        pool = found.source.split("/", 1)[0]
        if pool == doc.get("fast_pool"):
            return "fast", ""
        if pool and pool == doc.get("hdd_pool"):
            return "hdd", ""
        return f"other:{found.source}", ""
    if found.fstype == "fuse.mergerfs":
        return "hdd", ""
    if found.disk and found.disk == system_disk:
        return "system", ""
    array = doc.get("array")
    if array and re.fullmatch(rf"{re.escape(array)}-[dp][0-9]+", found.label or ""):
        return "hdd", found.label
    return f"other:{found.source}", ""


def verify(doc: dict, place_of: PlaceOf, system_disk: str) -> list[dict]:
    """One row per path of the expected map: id, path, expect, found, label, state (ok, wrong,
    absent). A wanted label must match too."""
    rows = []
    for item in doc.get("items", []):
        for p in item["paths"]:
            found, label = classify(place_of(p["path"]), doc, system_disk)
            if found == "absent":
                state = "absent"
            elif found == p["expect"] and (not p.get("label") or p["label"] == label):
                state = "ok"
            else:
                state = "wrong"
            rows.append(
                {
                    "id": item["id"],
                    "path": p["path"],
                    "expect": p["expect"],
                    "found": found,
                    "label": label,
                    "state": state,
                }
            )
    return rows


def wrong_lines(rows: list[dict]) -> list[str]:
    """`<id>: <path> is on <found>, should be on <expect>` for every wrong row."""
    out = []
    for r in rows:
        if r["state"] != "wrong":
            continue
        where = r["found"] + (f" ({r['label']})" if r["label"] else "")
        want = r["expect"]
        out.append(f"{r['id']}: {r['path']} is on {where}, should be on {want}")
    return out


def result(rows: list[dict], checked: int, by: str) -> dict:
    """The result file's content."""
    return {"checked": checked, "by": by, "items": rows}


def _when(ts: int) -> str:
    """A unix time as YYYY-MM-DD HH:MM, or "never"."""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "never"


def image_time(names: list[str]) -> int:
    """Unix time of the newest backup-omv-<YYYY-MM-DD>_<HH-MM-SS>.* file name, 0 when none."""
    best = 0
    for n in names:
        m = re.match(r"^backup-omv-(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})\.", n)
        if m:
            t = time.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}", "%Y-%m-%d %H:%M:%S")
            best = max(best, int(time.mktime(t)))
    return best


def status_lines(doc: dict, rows: list[dict], night: dict, image_ts: int) -> list[tuple[str, str]]:
    """`omve status` lines as (state, text): one per path, then the last good copies."""
    prot = {i["id"]: i.get("protection", []) for i in doc.get("items", [])}
    out = []
    for r in rows:
        found = r["found"] + (f" ({r['label']})" if r["label"] else "")
        where = "not created yet" if r["state"] == "absent" else f"on {found}"
        text = f"{r['id']}: {r['path']} {where} [{', '.join(prot.get(r['id'], []))}]"
        if r["state"] == "wrong":
            text += f", should be on {r['expect']}"
        out.append((r["state"], text))
    b, p = night.get("backup") or {}, night.get("parity") or {}
    last = [f"image {_when(image_ts)}"]
    if b.get("enabled"):
        last.append(f"borg {_when(int(b.get('last_ok') or 0))}")
    if p.get("enabled"):
        last.append(f"parity {_when(int(p.get('last_sync') or 0))}")
    out.append(("info", "last good copies: " + ", ".join(last)))
    return out
