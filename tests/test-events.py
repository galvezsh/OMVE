#!/usr/bin/env python3
"""Checks omve-events (SpyTower "Eventos" collector): journal parsers on sample lines taken from
the test VM (tests/events/, generic names), grouping, container/VM/mirror diffs and storage
(month files, spool, gzip, retention) in a temporary folder. Run: python3 tests/test-events.py"""
import gzip
import json
import os
import sys
import tempfile
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

sys.dont_write_bytecode = True      # no __pycache__ inside plugin/ (it would be packaged)
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "plugin", "openmediavault-omve", "usr", "sbin", "omve-events")
loader = SourceFileLoader("omve_events", SRC)
ev = module_from_spec(spec_from_loader("omve_events", loader))
loader.exec_module(ev)

failures = []


def check(name, cond, detail=""):
    """Record one check."""
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    if not cond:
        failures.append(name)


def find(events, type_, **v):
    """Events of a type whose values match."""
    return [e for e in events if e["type"] == type_ and all(e["v"].get(k) == x for k, x in v.items())]


def test_journal():
    """Parsers + trust + grouping on the sample journal."""
    seen, out = set(), []
    with open(os.path.join(HERE, "events", "journal.jsonl"), encoding="utf-8") as f:
        for line in f:
            out += ev.parse_entry(json.loads(line), seen)
    out = ev.group(out)
    s = find(out, "ssh_fail", user="nobody1")
    check("ssh: 2 connections of one invalid user grouped, close line not counted twice",
          len(s) == 1 and s[0]["v"]["n"] == 2 and s[0]["v"].get("last") == 1764755001, s)
    check("ssh: failed key login of a real user", len(find(out, "ssh_fail", user="sysadmin")) == 1)
    check("ssh: accepted login", len(find(out, "ssh_login", user="sysadmin", method="publickey")) == 1)
    check("ssh: byte-list MESSAGE decoded", len(find(out, "ssh_fail", ip="1.2.3.4")) == 1)
    w = find(out, "web_fail", user="intruder")
    check("web: 2 failures grouped", len(w) == 1 and w[0]["v"]["n"] == 2 and w[0]["level"] == "warn", w)
    check("web: successful login", len(find(out, "web_login", user="sysadmin")) == 1)
    check("faillock: lockout is bad", [e["level"] for e in out if e["type"] == "locked"] == ["bad"])
    su = find(out, "sudo_fail", user="sysadmin")
    check("sudo: real failure counted once, forged /home/x/sudo ignored", len(su) == 1 and su[0]["v"]["n"] == 1, su)
    check("samba: wrong password with IPv4", len(find(out, "smb_fail", user="smbuser", ip="192.168.122.234")) == 1)
    check("samba: unknown user with IPv6", len(find(out, "smb_fail", user="ghost", ip="fe80::1")) == 1)
    check("systemd: failed unit", [e["obj"] for e in out if e["type"] == "unit_failed"] == ["broken.service"])
    c = [e for e in out if e["type"] == "ct_restart_crit"]
    check("own event from root", len(c) == 1 and c[0]["obj"] == "pihole" and c[0]["kind"] == "containers")
    check("forged entries (uid 1000) ignored",
          not find(out, "ssh_fail", user="forged") and not [e for e in out if e["type"] == "alert_new"])
    check("every event has src and raw <= 300", all(e["src"] and len(e["raw"]) <= 300 for e in out))


def ct(id_="aaa", running=True, finished="2026-12-03T10:00:00Z", exit_=0, oom=False, restarts=0, health="healthy"):
    """One container snapshot entry."""
    return {"id": id_, "running": running, "started": "", "finished": finished, "exit": exit_,
            "oom": oom, "restarts": restarts, "health": health}


def test_containers():
    """Container diffs."""
    old = {"a": ct(), "b": ct(), "c": ct(), "d": ct(), "e": ct(), "f": ct(health="unhealthy"), "g": ct()}
    new = {
        "a": ct(finished="2026-12-03T10:05:00Z", exit_=1, restarts=3),          # crash loop
        "b": ct(running=False, finished="2026-12-03T10:05:00Z", exit_=2),        # died
        "c": ct(running=False, finished="2026-12-03T10:05:00Z", exit_=137, oom=True),
        "d": ct(running=False, finished="2026-12-03T10:05:00Z", exit_=143),      # docker stop
        "e": ct(health="unhealthy"),
        "f": ct(),                                                                # recovered
        "g": ct(id_="bbb", running=False, finished="2026-12-03T10:05:00Z", exit_=9),  # recreated
        "h": ct(),                                                                # new
    }
    exits = ev.docker_exits([{"Action": "die", "Actor": {"Attributes": {"name": "a", "exitCode": "3"}}},
                             {"Action": "start", "Actor": {"Attributes": {"name": "a"}}}])
    out = ev.diff_containers(old, new, 100, exits)
    types = {(e["obj"], e["type"]) for e in out}
    check("containers: restart loop with n and the exit code from docker events",
          find(out, "ct_restarted", name="a", n=3, exit=3) != [])
    out2 = ev.diff_containers(old, new, 100)
    check("containers: restart loop without events = no fake exit 0",
          "exit" not in find(out2, "ct_restarted", name="a")[0]["v"])
    check("containers: died with exit code", find(out, "ct_died", name="b", exit=2) != [])
    check("containers: OOM", ("c", "ct_oom") in types)
    check("containers: clean stop is info", ("d", "ct_stopped") in types)
    check("containers: unhealthy / healthy again", ("e", "ct_unhealthy") in types and ("f", "ct_healthy") in types)
    check("containers: recreated or new = no event", not any(o in ("g", "h") for o, _ in types), types)
    snap = ev.container_snapshot([{"Name": "/x", "Id": "0123456789abcdef", "RestartCount": 2,
                                   "Image": "sha256:abcdef0123456789abcdef", "Config": {"Image": "img:1"},
                                   "State": {"Running": True, "ExitCode": 0, "Health": {"Status": "starting"}}}])
    check("containers: snapshot from inspect", snap == {"x": {"id": "0123456789ab", "running": True, "started": "",
          "finished": "", "exit": 0, "oom": False, "restarts": 2, "health": "starting",
          "image": "img:1", "imgid": "sha256:abcdef012345"}}, snap)


def test_versions_disks():
    """apt history, image changes, pool state and scrub."""
    with open(os.path.join(HERE, "events", "apt-history.txt"), encoding="utf-8") as f:
        text = f.read()
    out, used = ev.parse_apt(text)
    check("apt: two complete runs, the half-written one left for later",
          len(out) == 2 and text[used:].lstrip().startswith("Start-Date: 2026-12-03"), (len(out), text[used:][:40]))
    up = out[1]["v"]
    check("apt: OMV version change, kernel, counts",
          up.get("omv") == "8.1.1-1 → 8.1.2-1" and up.get("kernel") == "6.17.14-1-pve-signed:amd64".split(":")[0]
          and up["up"] == 3 and up["inst"] == 1, up)
    check("apt: commandline kept as raw", out[1]["raw"] == "/usr/bin/apt-get --yes dist-upgrade")
    old = {"x": dict(ct(id_="aaa"), imgid="sha256:111", image="img:1"),
           "y": dict(ct(id_="bbb"), imgid="sha256:222", image="img:2")}
    new = {"x": dict(ct(id_="ccc"), imgid="sha256:999", image="img:1"),
           "y": dict(ct(id_="ddd"), imgid="sha256:222", image="img:2")}
    out = ev.diff_containers(old, new, 1)
    check("containers: recreated with a new image = ct_image, same image = nothing",
          [(e["obj"], e["type"], e["kind"]) for e in out] == [("x", "ct_image", "versions")], out)
    p = lambda h="ONLINE", fn="SCRUB", sc="FINISHED", s=10, e=20, err=0: {"health": h, "fn": fn, "scan": sc, "start": s, "end": e, "errors": err}
    old = {"tank": p(), "flash": p(), "gone": p(), "res": p(fn="RESILVER")}
    new = {"tank": p(sc="SCANNING", s=30, e=20), "flash": p(h="DEGRADED", s=40, e=50, err=3),
           "res": p(fn="RESILVER", sc="SCANNING", s=60)}
    out = {(e["obj"], e["type"], e["level"]) for e in ev.diff_pools(old, new, 100)}
    check("pools: scrub start, degraded, scrub end with errors, resilver, pool missing",
          out == {("tank", "scrub_start", "info"), ("flash", "pool_state", "bad"), ("flash", "scrub_end", "warn"),
                  ("res", "resilver_start", "warn"), ("gone", "pool_state", "bad")}, out)
    snap = ev.pool_snapshot({"pools": {"tank": {"state": "ONLINE", "scan_stats": {"function": "SCRUB", "state": "FINISHED",
                                                                                   "start_time": 1, "end_time": 2, "errors": 0}}}})
    check("pools: snapshot from zpool status JSON", snap["tank"] == p(s=1, e=2), snap)


def test_vms_mirror():
    """VM and mirror diffs."""
    old = {"a": "running (booted)", "b": "running (booted)", "c": "shut off (shutdown)", "d": "running (booted)"}
    new = {"a": "shut off (crashed)", "b": "shut off (shutdown)", "c": "running (booted)", "d": "running (booted)"}
    t = {(e["obj"], e["type"], e["level"]) for e in ev.diff_vms(old, new, 1)}
    check("vms: crash / stop / start, unchanged = nothing",
          t == {("a", "vm_crash", "bad"), ("b", "vm_stop", "info"), ("c", "vm_start", "info")}, t)
    check("mirror: ok -> failed is bad", [e["type"] for e in ev.diff_mirror("ok", {"state": "failed"}, 1)] == ["mirror_bad"])
    check("mirror: failed -> ok", [e["type"] for e in ev.diff_mirror("failed", {"state": "ok"}, 1)] == ["mirror_ok"])
    check("mirror: syncing -> ok = nothing", ev.diff_mirror("syncing", {"state": "ok"}, 1) == [])


def test_storage():
    """Spool while the dataset is missing, flush, month files, gzip, retention, spool cap."""
    with tempfile.TemporaryDirectory() as tmp:
        spool = os.path.join(tmp, "spool.jsonl")
        notmounted = os.path.join(tmp, "events")
        os.mkdir(notmounted)
        now = int(time.mktime((2026, 12, 3, 12, 0, 0, 0, 0, -1)))
        e1 = ev.event(now, "system", "bad", "unclean", "server", {}, "journal", "x")
        check("storage: plain folder (pool missing) -> spool",
              ev.store([e1], notmounted, 12, now, spool) == "spool" and len(ev.read_lines(spool)) == 1)
        real_ok = ev.store_ok
        ev.store_ok = lambda d: d == notmounted         # pretend the dataset is mounted
        try:
            nov = int(time.mktime((2026, 11, 20, 12, 0, 0, 0, 0, -1)))
            old = int(time.mktime((2025, 10, 1, 12, 0, 0, 0, 0, -1)))
            with open(os.path.join(notmounted, "2025-10.jsonl"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(notmounted, "2026-11.jsonl"), "w") as f:
                f.write(json.dumps(ev.event(nov, "system", "info", "boot", "server", {}, "journal", "")) + "\n")
            e2 = ev.event(now, "system", "info", "boot", "server", {}, "journal", "")
            check("storage: back -> spool flushed", ev.store([e2], notmounted, 12, now, spool) == "ok"
                  and not os.path.exists(spool))
            files = sorted(os.listdir(notmounted))
            check("storage: old month gzipped, older than 12 months deleted",
                  files == ["2026-11.jsonl.gz", "2026-12.jsonl"], files)
            check("storage: current month has spool + new event",
                  [x["type"] for x in ev.read_lines(os.path.join(notmounted, "2026-12.jsonl"))] == ["unclean", "boot"])
            ev.store([ev.event(nov, "system", "info", "vm_start", "v", {}, "libvirt", "")], notmounted, 12, now, spool)
            check("storage: late event appended to a gzipped month",
                  [x["type"] for x in ev.read_lines(os.path.join(notmounted, "2026-11.jsonl.gz"))] == ["boot", "vm_start"])
        finally:
            ev.store_ok = real_ok
        with open(spool, "w") as f:
            f.write("".join('{"n":%d,"pad":"%s"}\n' % (i, "x" * 90) for i in range(1000)))
        ev.trim_spool(spool, high=50_000, low=20_000)
        kept = ev.read_lines(spool)
        check("storage: spool cap keeps the newest", 0 < len(kept) < 1000 and kept[-1]["n"] == 999, len(kept))
        check("conf: defaults without file", ev.load_conf(os.path.join(tmp, "none")) == ("", 12))


if __name__ == "__main__":
    test_journal()
    test_containers()
    test_versions_disks()
    test_vms_mirror()
    test_storage()
    print(f"\n{len(failures)} failed" if failures else "\nall ok")
    sys.exit(1 if failures else 0)
