# Block 6 — Health and backups (+ container image updates)
Status: done (tested on VM 2026-11-29)

## What it does (all the OMV way, jobs tagged "OMVE" in their comment → re-runs never duplicate)
- SMART (Smart RPC): enabled, powermode standby (never wakes sleeping HDDs), every disk of the
  profile's pools monitored; short test weekly (Sun 03h, dayofweek 1-7 with 7 = Sunday) and long
  test monthly (day 1, 04h). Virtual disks without SMART only warn (omv_rpc_try).
- Scrubs (Zfs.setScrubJob): monthly per pool with e-mail on errors, unless a job already covers
  the pool or "*" (the ZFS plugin ships a monthly "*" job).
- Snapshots (Zfs.setSnapshotJob) from each dataset's `snapshots: {hourly|daily|weekly|monthly: N,
  recursive: bool}`; prefix omve-<unit>. `recursive` snapshots the dataset and all children at
  the same instant (use it on a service dataset, never on docker/, which would include _engine).
- Disk spin-down (v2, 2026-11-29) for the HARD disks of every pool (rotational=1; SSDs never):
  minutes = pool `spindown_minutes`, else `disks.spindown_minutes` (default 20); 0 = never.
  Disk with APM (`smartctl -g apm` shows a level or "Disabled") → OMV disk settings
  (DiskMgmt.setHdParm: apm 127 = lowest level that still allows standby, spindowntime code
  1-20 min ×12 / 30-min steps 241-251, writecache on, aam off; updates the existing entry),
  applied by OMV's smartmontools salt state into /etc/smartmontools/hdparm.d (run at boot by
  smartctl-hdparm.service and after resume). Disk without APM (e.g. some WD Red SMR models) → hd-idle
  (/etc/default/hd-idle, -a by-id -i seconds); hd-idle disabled again if no disk needs it.
  Checked on the VM: hd-idle path (QEMU disks have no APM) and the OMV path forced on one disk
  (entry, idempotent second run, generated smartctl line), then removed.
- System USB image: openmediavault-backup on the `use: backup` dataset (method dd, keep 4),
  run weekly by omve-sysbackup.timer (/usr/sbin/omv-backup). The dataset must be 0700: the
  image contains the whole system. Recovery USB: web UI → System → Backup (prepareRecoveryUsb).
- Mail check: warns when OMV e-mail notifications are off (alerts would be dropped).

## Container image updates (dashboard plugin 0.7: omve-update + omve-update.timer, daily)
- Compares each container image with its registry digest (docker buildx imagetools, no pull).
- `omve.update: auto` services: every AUTO_DAYS (14, /etc/default/omve-update) → ZFS snapshot of
  the stack's dataset (-r if the stack has its own dataset) → `docker compose pull/up -d` of
  those services only → healthy after 3 min, else red issue + e-mail with rollback steps.
- Everything else (`notify`, default): yellow issue "Hay versiones nuevas de: …".
- Stacks: all `auto` (user's choice, 2026-11-29: snapshots make rollback cheap); waits up to
  10 min for health (Nextcloud migrates its DB on upgrade). Postgres/Redis majors pinned.

## Verified on the VM
SMART/scrub/snapshot jobs created, a snapshot job run creates the snapshot, hd-idle with 4 HDDs
at 1800 s, omv-backup made a 2.2 GB zstd image + ESP + RESTORE-README (14 min), second run
changes nothing. Updater: auto service updated (new image id, snapshot taken, healthy), notify
service untouched and reported as a yellow issue.

## Not verified
Real SMART on physical disks; the failed-update path (e-mail + red issue); Recovery USB.
