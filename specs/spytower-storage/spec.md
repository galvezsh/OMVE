# 0.17 — SpyTower: array disks, parity and backups
Status: APPROVED (derived from DeRAID spec 005, approved 2026-12-05; go-ahead 2026-12-07)

## Goal
SpyTower shows the array tier and the backups with the same rules as the rest: read-only,
each fact in one place, problems once as issues linking to the detail, never waking a disk.

## Acceptance criteria
- AC1: Discos shows the array tier: each disk (label, data/parity, model, serial, size,
  used/free for data disks, asleep/active, SMART as for pool disks), the last parity sync and
  scrub (age, result) and the changes found by the last nightly run; those disks are no longer
  listed under "other disks".
- AC2: Discos shows the backups: last good backup (age), archives, repository size, database
  dumps, last integrity check, and whether the nightly job is running.
- AC3: Issues: array disk missing/not mounted → red; last sync older than 2 days → yellow,
  older than 7 → red; scrub or status errors → red; sync held back → yellow with a link to OMV's
  SnapRAID page; backup failed or last good one older than 2 days → red; dump failed → red;
  check failed → red. No issue before the first nightly run has had time to happen (2 days).
- AC4: Resumen › Almacenamiento shows one usage line for the array tier (MergerFS total via
  statfs); nothing repeated between Resumen and Discos.
- AC5: Reading the state never spins up a sleeping disk (statfs and files only; checked on the
  VM with the disks asleep).
- AC6: All new texts in the 6 languages (tests/test-lang.py).
