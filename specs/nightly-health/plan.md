# 0.16 — Plan
SnapRAID 12.4 (openmediavault-snapraid 8.0.3): `snapraid diff` lists `remove <path relative to
the disk>` and a summary (`N removed`); rc 1 = error. sync refuses ("All the files previously
present in disk … are now missing") when a whole disk lost its files: reported as failed (the
owner decides: `--force-empty sync`).
- omve-nightly step_parity: diff → removed lines not starting with `remove <backup folder>/borg/`
  → held (> delete_threshold, e-mail mail_parity_held) or `sync`; step_scrub on
  array.scrub.weekday: `scrub -p P -o D`, then `status` ("No error detected" or the count).
- health.sh: watched_disks / array_disk_paths: SMART jobs and spindown (spindown_disk) for
  array disks with disks.spindown_minutes. storage.sh pool_tune: autotrim=on on fast pools.
- /etc/omve/array.json (array_write_info) for SpyTower (0.17).
