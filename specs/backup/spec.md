# 0.15 — Backups: nightly BorgBackup copy of the fast pool
Status: APPROVED (derived from DeRAID spec 003, approved by the owner 2026-12-05; go-ahead to
build 0.15-1.0 given 2026-12-07)

## Goal
The fast pool (SSD/NVMe, ZFS mirror) has redundancy and snapshots, but both live on the same
disks: a lost pool loses them too. A versioned, encrypted copy on the hard disks is the real
backup. An off-server copy comes later (3-2-1).

Naming: the tool is BorgBackup, but everything the owner sees says "backups" ("copias de
seguridad"): profile key `backup:`, `omve` messages, SpyTower, e-mails. "Borg" only in code,
logs and technical docs.

## User stories
- As the owner, I want a versioned copy of my containers' data every night, so I can bring back
  a file or a whole service as it was days ago, even if both SSDs die.
- As the owner, I want database copies that can really be restored, without stopping services.
- As the owner, I want to see and restore my backups from OMV's web UI too.

## Acceptance criteria
- AC1: Profile `backup:` (off in the template): enabled, passphrase, keep {daily, weekly,
  monthly} (7/4/6), check_day (1), exclude []. `nightly.time` ("01:30") starts the nightly run.
  A dataset may say `backup: false`. profile_check: with backup on there must be a fast pool and
  exactly one `use: backup` folder, on a bulk ZFS pool or on array (never on the fast pool).
- AC2: The repository is `<backup folder>/borg` (on array: the folder on the FIRST data disk,
  through its own path, not MergerFS; the `use: backup` shared folder also points to that disk,
  so the weekly system image lands next to it). Encrypted (repokey-blake2); the passphrase comes
  from the profile, else OMVE_BACKUP_PASSPHRASE in /root/omve.secrets, else it is generated,
  saved there and shown once so the owner keeps it in a password manager. Created once, reused.
- AC3: The repository is registered in OMV's BorgBackup plugin (shared folder `omve-backups`,
  existing repo, no plugin schedule), so the owner can list, mount and extract archives in OMV.
- AC4: Every night (sbin/omve-nightly, timer omve-nightly.timer): database dumps first
  (containers labelled `omve.backup.db` = postgres | mariadb | sqlite:/path/in/container,
  written to <fast pool>/.omve-dumps), then one recursive ZFS snapshot per fast pool, then ONE
  Borg archive of every mounted dataset of the fast pools taken from that snapshot (paths
  `<pool>/<dataset>/...`), except `use: docker-data`, `use: vms`, `backup: false` (and their
  children) and `backup.exclude`; then the snapshot is destroyed, old archives pruned (keep)
  and space compacted.
- AC5: An integrity check (`borg check`) runs on `check_day` of each month.
- AC6: The result of every step is kept in /var/lib/omve/nightly.json (last good backup,
  archive count, repository size, dumps, check); a failure there is a red SpyTower issue and an
  e-mail (0.17 + omve-alert).
- AC7: Restore is documented in the README (OMV UI and command line) and tested on the VM: one
  file, one folder and one database brought back from an older archive.
- AC8: Idempotent: re-running `omve install`/`omve backup` changes nothing when all is in place;
  `omve backup --now` runs the nightly job at once.

## Out of scope
Off-server copy (later spec); backing up the hard disks (SnapRAID covers a disk failure; media
can be obtained again); VM disks (`use: vms`).
