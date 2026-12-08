# 0.16 — Tasks
- [x] T1: array.delete_threshold, array.scrub keys + checks + tests.
- [x] T2: omve-nightly parity sync with threshold (Borg removals ignored), weekly scrub, status.
- [x] T3: SMART + spin-down for array disks, autotrim on fast pools, array.json.
- [x] T4: VM tests.

## Results (2026-12-07, VM)
60 MB file backed up then deleted: Borg's prune+compact removed 6 files of its repository on
bulk-d1 each run; with delete_threshold forced to 0 the sync still ran ("0 borrados"). Three
real files deleted on /mnt/bulk with threshold 0 → `held`, removed 3, no sync. Forced scrub
(OMVE_NIGHTLY_SCRUB=1) 12 %: ok, status 0 errors. Sync after a disk lost ALL its files: SnapRAID
refuses → result failed with its message (red issue in 0.17). hd-idle lists the 4 WD disks, 8
SMART jobs for them, autotrim on flash, timer next 01:30. shellcheck 0. E-mail of the held sync
not delivered (VM has no mail): code path only.
