# 0.15 — Tasks
- [x] T1: Profile keys + checks + tests (tests/test-profile.py: 10 new cases).
- [x] T2: lib/backup.sh: location, passphrase, repo, OMV registration, conf, timer; omve backup.
- [x] T3: sbin/omve-nightly: dumps, snapshot tree, create, prune/compact, check, result file.
- [x] T4: array backups share on the first data disk; README (Block 9 + restore), stacks label.
- [x] T5: VM: install, backup --now, contents, restore of a file, a folder and 3 databases.

## Results (2026-12-07, VM in the 0.14 state: flash ZFS + array bulk 3 data + 1 parity)
`omve install` rc=0 in 70 s: repository created on bulk-d1 (/srv/dev-disk-by-uuid-…/backups/
borg), share `backups` moved from MergerFS to bulk-d1, omve-backups + BorgBackup repo `omve`
in OMV, timer 01:30. `omve backup --now` rc=0 in 9 s: dumps of postgres:17, mariadb:11 and an
SQLite file in an alpine container all ok; archive paths flash/..., flash/.omve-dumps/*; excluded
(0 entries): _engine, vms, transmission/incomplete (backup: false), snapraid.content,
.omve-cache; no snapshot or mount left behind. Restore from the older archive: nota.txt v1,
carpeta/ (3 files) put back; the old pg dump into a fresh postgres container gives pg-v1 (live
db pg-v2); old MariaDB dump holds maria-v1; old SQLite copy holds lite-v1. Archive names have
seconds (two runs in one minute collided). Forced check (OMVE_NIGHTLY_CHECK=1): ok.
shellcheck 0. Not tested: a wrong passphrase in the profile (code path: stops before writing
backup.pass), a ZFS-pool backup folder (tank/backups) — covered by the 1.0 full test.
