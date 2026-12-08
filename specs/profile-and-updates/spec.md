# 0.13 — One complete profile, automatic update rollback, optional KVM check
Status: approved (2026-12-05)

First step of the `new-features` branch (merged into main and released as 1.0 when every step
below is tested). Code already written and tested for DeRAID (the project folded back into OMVE
on 2026-12-05) is ported here; OMVE keeps its own names (omve-*, omve-media) and its Eventos.

## Goal
One profile file with every setting visible (no hidden defaults), checked strictly, plus image
updates that undo themselves when they break a service.

## User stories
- As the owner, I want ONE profile file that shows every setting with its value, so nothing is
  hidden in defaults.yaml and a typo in a key name is never silently ignored.
- As the owner, I want every optional block to be switchable in that file (Docker, VMs,
  SpyTower; later the array mode and backups).
- As the owner, I want a broken automatic image update to go back by itself, data included.
- As the owner, I want Docker's datasets compressed harder (many small text files), the rest
  as fast as possible.

## Acceptance criteria
- AC1: `profiles/profile.yaml` replaces defaults.yaml + example.yaml: every key, commented,
  with its value; generic names. OMVE reads only the owner's copy (no merge, no default value
  in the code); a folder given to `--profile` may hold perfil.yaml or profile.yaml.
- AC2: profile_check.py stops before any change, with a Spanish message naming the key, on a
  missing key, an unknown or misspelt key, or a wrong value. Optional keys only where the
  template says so (per-pool import/wipe; per-dataset properties, use, folders, owner, share,
  snapshots).
- AC3: Every optional block has `enabled:` (docker, virtualization, dashboard). The template
  keeps virtual machines ON; with `virtualization.enabled: false` nothing of KVM is installed,
  preflight does not require hardware virtualization and SpyTower hides the VM card.
- AC4: Compression: lz4 on every pool (as now); the template sets `compression: zstd` (level 3)
  on the Docker datasets (`use: compose`, `use: docker-data` and the service datasets under
  them) and shows a database dataset with lz4 and a small recordsize.
- AC5: Automatic image updates: before updating a stack its running images are recorded and its
  dataset snapshotted (as now); if it is not healthy within 10 minutes, the stack is stopped, its
  own dataset (and children) rolled back to that snapshot, the previous images re-tagged and
  started, and an e-mail says so (yellow issue). If that fails too: red issue and the e-mail
  gives the manual steps. A stack without its own dataset gets only its images back (rolling back
  the parent would undo the other stacks' writes). Texts in the 6 languages.
- AC6: tests/test-profile.py: the template passes; missing, unknown and wrong keys fail with
  the expected message; every key the code reads exists in the template. Other tests pass,
  shellcheck clean.
- AC7: Full test on the VM from a clean OMV: stage 1, stage 2, a third run changes nothing;
  a test stack whose new image is unhealthy is rolled back (data and images).
- AC8: The owner's private profile is converted to the new complete format before the migration
  (the check lists every missing key).

## Out of scope (next steps of new-features, one spec each)
- 0.14 `array:` mode for the hard disks: XFS per disk + MergerFS + SnapRAID through OMV's
  plugins, as an alternative to a ZFS pool (the fast tier stays ZFS).
- 0.15 `backup:` Borg backups (OMV plugin) of the fast tier, database dumps by container label.
- 0.16 Health and the nightly order, one timer, efficient and correct: database dumps → ZFS
  snapshot → Borg (from the snapshot) → SnapRAID sync (deletion threshold that ignores Borg's own
  clean-up) → weekly scrub; hard-disk spin-down for the array disks.
- 0.17 SpyTower: array/SnapRAID and backup views and issues (never waking a sleeping disk),
  Eventos sources for them.
- 1.0: full VM tests with both hard-disk layouts (ZFS pool and array), then the real server.

## Open questions
None (decided with the owner on 2026-12-05).
