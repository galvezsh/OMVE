#!/usr/bin/env python3
"""Tests for lib/profile_check.py and profiles/profile.yaml (spec 0.13 AC1, AC2, AC6).

- the template passes the check;
- a missing key, an unknown key, a removed key, a wrong role and a bad value each fail with a
  message naming the key;
- every key the Bash code reads with cfg '.a.b' exists in the template (no hidden defaults).
Run: python3 tests/test-profile.py
"""
import copy
import glob
import json
import os
import re
import subprocess
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
CHECK = os.path.join(ROOT, "lib", "profile_check.py")
with open(os.path.join(ROOT, "profiles", "profile.yaml"), encoding="utf-8") as f:
    TEMPLATE = yaml.safe_load(f)
failures = 0


def check(profile):
    """Run profile_check.py on a profile; return (exit code, output)."""
    r = subprocess.run([sys.executable, "-I", CHECK], input=json.dumps(profile),
                       capture_output=True, text=True)
    return r.returncode, r.stdout


def case(name, profile, want_rc, want_text=""):
    """One test: expected exit code and a text the output must contain."""
    global failures
    rc, out = check(profile)
    good = rc == want_rc and want_text in out
    failures += not good
    print(f"{'ok  ' if good else 'FAIL'} {name}" + ("" if good else f"\n     rc={rc} out={out!r}"))


def changed(fn):
    """A copy of the template changed by fn."""
    p = copy.deepcopy(TEMPLATE)
    fn(p)
    return p


case("template passes", TEMPLATE, 0)
case("missing key", changed(lambda p: p["mail"].pop("tls")), 1, "mail.tls: this key is missing")
case("missing nested key", changed(lambda p: p["memory"].pop("zram_percent")), 1,
     "memory.zram_percent: this key is missing")
case("missing key in a list item", changed(lambda p: p["services"][0].pop("groups")), 1,
     "services[1].groups: this key is missing")
case("unknown key", changed(lambda p: p["docker"].update(enable=True)), 1,
     "docker.enable: unknown key")
case("unknown top-level key", changed(lambda p: p.update(extra=1)), 1, "extra: unknown key")
case("missing disks.spindown_minutes", changed(lambda p: p["disks"].pop("spindown_minutes")), 1,
     "disks.spindown_minutes: this key is missing")
case("removed key usb", changed(lambda p: p.update(usb={"care": True})), 1, "usb: now called system")
case("wrong role", changed(lambda p: p["pools"][0].update(role="ssd")), 1, "role must be bulk")
case("pool spin-down out of range", changed(lambda p: p["pools"][0].update(spindown_minutes=999)), 1,
     "spindown_minutes from 0")
case("unknown pool key", changed(lambda p: p["pools"][1].update(spindown=5)), 1,
     "pools[2].spindown: unknown key")
case("bad value", changed(lambda p: p["ssh"].update(port=70000)), 1, "ssh.port")
case("backup dataset must be 0700", changed(lambda p: next(
    d for d in p["datasets"] if d.get("use") == "backup")["owner"].update(mode="0750")), 1,
     "for backups must have owner.mode")
case("unknown use", changed(lambda p: p["datasets"][0].update(use="media")), 1, "use must be one of")
case("optional dataset keys may be left out",
     changed(lambda p: p["datasets"].append({"path": "tank/photos"})), 0)
case("not a map", ["a"], 1, "must be a map")


def array_on(p):
    """Turn the template's array example on (its disks are not in any pool)."""
    p["array"]["enabled"] = True


case("array enabled is valid", changed(array_on), 0)
case("array disk also in a pool", changed(lambda p: (array_on(p), p["array"]["data"].append(
    p["pools"][0]["create"][0]["mirror"][0]))), 1, "is also in a ZFS pool")
case("array three parity disks", changed(lambda p: (array_on(p), p["array"].update(
    parity=["ata-A", "ata-B", "ata-C"]))), 1, "1 or 2 parity disks")
case("array name too long", changed(lambda p: (array_on(p), p["array"].update(name="verylongname"))), 1,
     "8 at most")
case("array name of a pool", changed(lambda p: (array_on(p), p["array"].update(name="tank"))), 1,
     "is already the name of a ZFS pool")
case("array second use backup", changed(lambda p: (array_on(p), p["array"]["folders"].append(
    {"path": "backups", "use": "backup", "owner": {"mode": "0700"}}))), 1, "use: backup is already taken")
case("array folder with ..", changed(lambda p: (array_on(p), p["array"]["folders"].append(
    {"path": "media/../etc"}))), 1, "invalid relative path")
case("array bad policy", changed(lambda p: (array_on(p), p["array"].update(create_policy="best"))), 1,
     "create_policy")
case("array bad scrub weekday", changed(lambda p: (array_on(p), p["array"]["scrub"].update(weekday="sunday"))), 1,
     "array.scrub.weekday")
case("array scrub percent over 100", changed(lambda p: (array_on(p), p["array"]["scrub"].update(percent=150))), 1,
     "array.scrub.percent")


def backup_on(p):
    """Turn the template's backups on (tank/backups is the use: backup folder)."""
    p["backup"]["enabled"] = True


case("backup enabled is valid", changed(backup_on), 0)
case("backup without a fast pool", changed(lambda p: (backup_on(p), [x.update(role="bulk") for x in p["pools"]])), 1,
     "there is no fast pool")
case("backup folder on the fast pool", changed(lambda p: (backup_on(p), [d.update(path="flash/backups")
     for d in p["datasets"] if d.get("use") == "backup"])), 1, "is on the fast pool")
case("backup on array", changed(lambda p: (backup_on(p), array_on(p),
     p.update(datasets=[d for d in p["datasets"] if d.get("use") != "backup"]),
     p["array"]["folders"].append({"path": "backups", "use": "backup", "owner": {"mode": "0700"}}))), 0)
case("backup without use: backup", changed(lambda p: (backup_on(p),
     p.update(datasets=[d for d in p["datasets"] if d.get("use") != "backup"]))), 1, "use: backup")
case("backup keep nothing", changed(lambda p: (backup_on(p), p["backup"].update(keep={"daily": 0, "weekly": 0, "monthly": 0}))), 1,
     "keep at least one backup")
case("backup short passphrase", changed(lambda p: p["backup"].update(passphrase="corta")), 1, "backup.passphrase")
case("backup exclude with ..", changed(lambda p: p["backup"].update(exclude=["flash/../etc"])), 1, "backup.exclude")
case("nightly bad time", changed(lambda p: p["nightly"].update(time="25:00")), 1, "nightly.time")
case("dataset backup not a bool", changed(lambda p: p["datasets"][0].update(backup="no")), 1, "backup")
case("array unknown folder key", changed(lambda p: p["array"]["folders"][0].update(snapshots={})), 1,
     "array.folders[1].snapshots: unknown key")
rc, out = check(changed(lambda p: p["admin"].pop("uid")))
failures += out.count("admin.uid") != 1
print(f"{'ok  ' if out.count('admin.uid') == 1 else 'FAIL'} a missing key is reported once")


def has_path(node, parts):
    """True if the dotted path exists in the template (lists: any item)."""
    if not parts:
        return True
    if isinstance(node, list):
        return any(has_path(i, parts) for i in node)
    return isinstance(node, dict) and parts[0] in node and has_path(node[parts[0]], parts[1:])


srcs = [os.path.join(ROOT, "omve")] + glob.glob(os.path.join(ROOT, "lib", "*.sh"))
used = set()
for src in srcs:
    with open(src, encoding="utf-8") as f:
        used |= set(re.findall(r"cfg '\.([a-z_][a-z0-9_.]*)'", f.read()))
missing = sorted(k for k in used if not has_path(TEMPLATE, k.split(".")))
failures += bool(missing)
print(f"{'ok  ' if not missing else 'FAIL'} keys read by the code ({len(used)}) are in the template"
      + (f": missing {missing}" if missing else ""))

print("\nall ok" if not failures else f"\n{failures} failed")
sys.exit(1 if failures else 0)
