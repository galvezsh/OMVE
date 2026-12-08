# Block 8 — System disk care and mirror

> **MIRROR PART REMOVED 2026-12-08** (owner's decision; system disk care stays): no second system disk. The weekly system image
> (Block 6, OMV backup plugin) on the array is the safety net; SpyTower shows it instead.
Status: done (tested on the VM 2026-12-03)

## Goal
The server boots from ONE disk (USB stick, SSD, NVMe or even an HDD). If it dies, the server does
not boot until OMV is reinstalled. A second system disk, always plugged and kept in sync, lets
the server boot again by itself (or by moving one stick) with at most one interval of changes lost.

## User stories
- As the owner, I want the system disk to be written as little as possible, whatever its type,
  so it lasts longer (an HDD can also stop spinning).
- As the owner, I want a second system disk kept as a bootable copy, every N minutes/hours, so
  a dead system disk is not a reinstall.
- As the owner, I want SpyTower to show both disks (model, size, SN, /dev) and the last sync,
  and to warn me when there is no mirror, the mirror is missing or a sync fails.

## Acceptance criteria
Profile
- AC1: `system:` replaces `usb:` (no compatibility with old profiles): `care` (bool, default
  true), `journal_max`, `writecache_flush_daily`, `mirror: {disk, every, warn}`; `disk` = a name
  in /dev/disk/by-id (or null = no mirror), `every` = 15m..24h (default 1h), `warn` bool
  (default true). profile_check rejects bad values and a mirror disk that is in a pool.
Care (Block 1)
- AC2: With `care: true` the low-write care (writecache, no disk swap, noatime, journal cap,
  removable EFI path) is applied to the system disk of ANY type; `care: false` skips it.
Mirror (Block 8, at the end of `omve install`, and alone with `omve system-mirror [--dry-run]`)
- AC3: No `mirror.disk`: nothing is written; the sync timer is off; with `warn: true` a warning.
- AC4: OMVE refuses a mirror disk that is the disk the system runs from, is part of a ZFS pool,
  has a mounted partition, is too small (used space of / + 2 GiB + ESP), or the server boots in
  BIOS (legacy) mode. Nothing is written in those cases.
- AC5: A disk not yet prepared by OMVE is partitioned (ESP + system) with ITS OWN identifiers.
  If it holds any data, OMVE first shows model, size and SN and asks to type the last 4
  characters of the SN in a terminal; a wrong answer or no terminal = nothing is touched.
  `--dry-run` only says what it would do.
- AC6: A sync copies only the changes of the system to the mirror, makes the mirror bootable on
  its own (its fstab and GRUB point to its own identifiers; removable EFI path) and then checks
  it (fstab, GRUB, kernels, EFI loader). Result (time, MB changed, check, error) is saved.
- AC7: Syncs run every `every` (timer), never two at once, at low priority, and once at the end
  of Block 8. A sync never formats or partitions anything: an unprepared disk = error "run omve
  system-mirror".
- AC8: If the server booted FROM the mirror disk (the main one died), the sync writes nothing
  and reports it (red); `omve` stops with what to do (put a new disk in the profile).
- AC9: Re-running Block 8 with the same profile changes nothing but a sync.
SpyTower (read-only)
- AC10: Resumen ends with the card "Disco de sistema": main and mirror boxes (model · size,
  SN, /dev, state), arrow "replicar en", then: every, last good sync (time + ago), MB changed,
  check. No SMART/wear there (Discos view).
- AC11: Issues: no mirror and warn → yellow (hideable); mirror not plugged → yellow with its SN;
  sync or check failed, or no good sync for 3 intervals → red; booted from the mirror → red.
  Red ones go out by e-mail like every red issue.
- AC12: Containers and VMs tables say "Autoarranque". Discos view: no usage bar per pool; the
  scrub/resilver status goes right after the pool state in the pool title.

## Out of scope
RAID of the system disk (mdadm/ZFS root: OMV does not support it), BIOS/legacy boot, NVRAM boot
entries (the firmware boots the mirror from its removable EFI path), copying the data pools.

## Open questions
None (name of the card stays "Disco de sistema" unless the user changes it).

## Verified on the VM (2026-12-03, second USB disk "ESPEJO0001")
- Empty disk prepared without questions; first sync 5 GB in 4-6 min, next ones ~60-150 MB in ~1 min.
- Main disk removed, boot order 2 = mirror: the VM booted from the mirror, all services running,
  pools ONLINE; sync and `omve system-mirror` refused to write (booted_from_mirror). Main disk
  back: next sync OK.
- Mirror unplugged live → `missing` + yellow issue with its SN; label broken → `not_prepared` +
  red issue in getAlerts (e-mail); re-prepare: no terminal → refused, wrong 4 characters →
  refused, right ones → prepared and synced. Profile without disk → timer removed + yellow issue;
  `every` 30m → timer updated. Re-run of `omve install`: only a sync. shellcheck clean.
- SpyTower: card in the 5 states and the Discos header checked with the real VM data (mock page).
## Not verified
Real hardware (firmware boot order with two Kingston sticks); a real write error on the mirror.
