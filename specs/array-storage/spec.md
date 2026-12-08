# 0.14 — `array:` mode for the hard disks (XFS + MergerFS + SnapRAID)
Status: approved (2026-12-06; requirements = DeRAID spec 002, approved by the owner 2026-12-05;
the owner asked to go on with 0.14 and test it on the VM)

## Goal
An alternative to a ZFS pool for the hard disks: each disk keeps whole files on its own XFS,
MergerFS shows them as one folder, SnapRAID keeps parity on one or two disks. The fast tier
(SSD/NVMe) stays ZFS. Everything through OMV's own plugins, with OMVE's guards.

## User stories
- As the owner, I want each hard disk to hold whole files on its own file system, pooled into
  one folder, so a dead disk loses only its own files and only one disk spins up to watch a film.
- As the owner, I want parity on one disk that repairs a dead disk or damaged files, without
  using RAM all day.
- As the owner, I want to add a hard disk in minutes, without rebuilding or moving anything.
- As the owner, I want my folders (media, downloads, backups) with owner, permissions, OMV shared
  folders and Samba shares, as with ZFS datasets.

## Profile
`array:` with `enabled` (false in the template: hard disks in a ZFS pool), `name`, `mountpoint`,
`data` (by-id list), `parity` (1 or 2 by-id), `create_policy` (epmfs), `min_free` (50G), `wipe`,
`folders` (path, optional folders/owner/share/use as datasets; no snapshots, no properties).

## Acceptance criteria
- AC1: Each data and parity disk gets one GPT partition with XFS and a label (`<name>-dN`,
  `<name>-pN`), mounted by OMV (FileSystemMgmt.setMountPoint, /srv/dev-disk-by-uuid-*). A disk
  that already carries our XFS with a label of this tier is reused as it is.
- AC2: A MergerFS pool (openmediavault-mergerfs) over the data disks with the profile's create
  policy and minimum free space, file caching off, at /srv/mergerfs/<name>, bind-mounted at the
  profile's mountpoint (/mnt/<name>).
- AC3: SnapRAID (openmediavault-snapraid): one array `<name>`, data disks (data + content),
  parity disks (paritynum 1, 2), one more content file on the first fast ZFS pool. A parity
  disk smaller than the largest data disk stops the script before any change.
- AC4: A new data disk in the profile is formatted and added to MergerFS and SnapRAID; no data
  moves and nothing else is touched. Nothing is ever removed from the tier by OMVE.
- AC5: Folders exist on every data disk (so epmfs keeps a new folder's files on one disk) and
  get owner, mode and default ACL; OMV shared folders on the MergerFS pool and Samba shares as
  listed. A folder may carry `use: backup` (system image, Block 6).
- AC6: A file copied into a new series folder lands on the data disk with most free space; the
  next files in that folder land on the same disk.
- AC7: Guards: a disk not in the profile is never touched; a disk in use stops the script; a
  disk with other data needs `wipe: true` AND the tier name typed in a terminal; a disk listed
  both in `array` and in a pool, or twice, is rejected by the profile check.
- AC8: `--dry-run` prints every change and changes nothing; a second run changes nothing;
  `omve storage` runs it; with `enabled: false` nothing of it is installed.
- AC9: VM test: 2 data + 1 parity from blank disks in a full install, a third data disk added
  later, AC6 checked, `snapraid sync` and `snapraid status` work, shellcheck clean.

## Out of scope (next steps)
Scheduled sync/scrub, deletion threshold and spin-down of these disks (0.16); Borg (0.15);
SpyTower views (0.17); removing or replacing a disk (documented by hand: SnapRAID `fix`).

## Open questions
None blocking. Decided here (owner may revise): key name `array:`, labels `<name>-dN/-pN`
(name at most 8 characters: XFS labels hold 12), content files on all data disks + fast pool.
