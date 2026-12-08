# 0.14 — Tasks

- [x] T1: Profile `array:` in the template + SCHEMA + checks + tests (AC7 profile part).
  Check: tests/test-profile.py.
- [x] T2: lib/array.sh: disks (GPT + XFS + label, OMV mount), MergerFS + bind mount, SnapRAID
  array/drives (AC1-AC4, AC7). Check: bash -n, shellcheck in the VM.
- [x] T3: Folders on every data disk, owner/mode/ACL, shared folders, Samba, use: backup
  (AC5). Check: VM.
- [x] T4: Docs (README, AGENTS, CONTEXT), versions 0.14.0.
- [x] T5: VM: full install with array (2 data + 1 parity), rerun 0 changes, add a third data
  disk, AC6, snapraid sync/status, dry-run (AC8, AC9).

## Results (2026-12-06, VM from `deraid-limpio`, tmp/fulltest.sh perfil-vm-array + tmp/arraytest.sh)
Full install rc=0 (stages 1-2), rerun 62 s with 0 changes. bulk-d1, bulk-d2, bulk-p1 XFS
mounted by OMV under /srv; MergerFS /srv/mergerfs/bulk (epmfs, minfree, cache.files=off) bound
at /mnt/bulk (mnt-bulk.mount); SnapRAID bulk.conf: 2 data + content each, parity, content on
/mnt/flash. Folders on every data disk, shares media/ and backups/, system image on backups.
AC6: new series folder went to the emptiest disk (d1, d2 held 600 MB) and all 3 episodes
stayed there. AC4: a third WD disk added as bulk-d3 in 80 s, MergerFS + SnapRAID updated, nothing moved;
found and fixed: the running MergerFS kept 2 branches until reboot → array_live_branches sets
user.mergerfs.branches live (checked: 3 branches, a new file landed on d3). `snapraid -c
/etc/snapraid/bulk.conf sync` + status: no error. Reboot: all mounted, smbd up. Dry-run prints
only. shellcheck 0. Not tested: a disk with old data (wipe + typed name), 2 parity disks, a
parity disk too small (code path only).
