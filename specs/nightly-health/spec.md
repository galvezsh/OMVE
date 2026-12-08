# 0.16 — Nightly order and hard-disk health: parity sync, scrub, spin-down
Status: APPROVED (derived from DeRAID spec 004, approved 2026-12-05; go-ahead 2026-12-07)

## Goal
Keep both tiers healthy by themselves: parity up to date after the backup, files on the hard
disks verified, idle hard disks asleep, the fast pool scrubbed and trimmed.

## User stories
- As the owner, I want new films protected by parity the night after I add them.
- As the owner, I want a mass deletion by mistake NOT to be synced into the parity.
- As the owner, I want every file on the hard disks verified every few months.
- As the owner, I want idle hard disks to stop spinning, array ones too.

## Acceptance criteria
- AC1: One nightly job, in this order: dumps → snapshot → backup (0.15) → SnapRAID sync →
  SnapRAID scrub (weekly) → backup check (monthly). A failed step does not stop the next ones.
- AC2: Before syncing, `snapraid diff`: if more files than `array.delete_threshold` (50) were
  removed, the sync is held back, recorded and an e-mail is sent; the owner syncs in OMV
  (SnapRAID page) if the deletion was wanted. Files removed inside the backup repository (Borg
  cleans its own old pieces) do not count.
- AC3: `array.scrub` {percent 12, older_days 10, weekday sun}: on that weekday a scrub checks
  that share of the blocks older than N days (all data verified in ~2 months); percent 0 = off.
- AC4: array hard disks spin down after `disks.spindown_minutes` (APM through OMV, else
  hd-idle), like pool disks; they are also watched by SMART like pool disks.
- AC5: Fast pools: autotrim on (set at creation and on re-run) and the monthly scrub as today.
- AC6: Results (last sync/scrub, held count, changes, errors) in /var/lib/omve/nightly.json.
- AC7: Without array and without backups the timer is not installed; turning both off removes
  it.

## Out of scope
SpyTower views and issues (0.17). OMV's own SnapRAID "scheduled diff" stays off (OMVE's job
replaces it, so the Borg exclusion works).
