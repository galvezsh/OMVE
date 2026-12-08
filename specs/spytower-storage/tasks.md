# 0.17 — Tasks
- [x] T1: RPC: array tier, parity, backups, issues, storage line.
- [x] T2: Page: two cards in Discos; texts in 6 languages (tests/test-lang.py ok).
- [x] T3: VM: states and issues, no disk I/O while reading, screenshot.

## Results (2026-12-07, VM, plugin 0.23.0)
getDisks: bulk 4 disks (role, space, SMART), sync/scrub/changes; backup card (2 archives,
7.70 MiB, 3 dumps ✓, check ok); others without the WD disks; getStorage line bulk 4 % ONLINE.
Issues with edited state files: held → yellow (link /services/snapraid); backup failed, dump
of a stopped container, check failed → red (link /services/borgbackup/repos); sync 3 d →
yellow, 8 d → red; SnapRAID errors, failed sync, failed scrub → red; a data disk not mounted and
one missing → red, storage line DEGRADED. 15 RPC reads (overview, disks, storage): 0 reads and
0 writes on the 4 WD disks (/sys/block/*/stat). QEMU does not emulate standby, so "asleep" was
checked through the I/O counters only. Screenshot tmp/mock/discos-017.png (git-ignored).
