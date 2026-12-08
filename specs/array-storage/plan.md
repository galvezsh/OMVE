# 0.14 — Plan

## Versions (checked on the VM 2026-12-06, OMV 8.8.3)
openmediavault-mergerfs 8.0.5 (mergerfs 2.42.0), openmediavault-snapraid 8.0.3 (snapraid 12.4),
xfsprogs from Debian 13. Both plugins come from the omv-extras repo (already set by Block 1).

## OMV APIs used (read from the plugins' engined/rpc *.inc and datamodels)
- FileSystemMgmt.setMountPoint {id: /dev/disk/by-uuid/<fs uuid>} → mntent, then apply (fstab).
  (FileSystemMgmt.create is a background job without labels: OMVE formats itself, OMV mounts.)
- Mergerfs.set {uuid, name, paths "a:b:c", createpolicy, minfreespace, minfreespaceunit,
  options} → pool + hidden mntent fuse.mergerfs at /srv/mergerfs/<name>. Existing pool: same
  call with its uuid and mntentref (paths updated when a disk is added).
- SnapRaid.setArray {uuid, name}; SnapRaid.setDrive {uuid, arrayref, mntentref, name, content,
  data, parity, paritynum, paritysplit}; drives found by mntentref.
- ShareMgmt.set with mntentref = the MergerFS pool's mntent and reldirpath "<folder>/".

## Code
- `lib/array.sh` (new, sourced like the other areas): array_disk_prepare (state: ours / free /
  data / busy, GPT + mkfs.xfs -L, setMountPoint), array_mergerfs, array_bind (systemd mount
  unit for /mnt/<name>, Requires the /srv/mergerfs unit), array_snapraid, array_folders,
  array_shares (reuses dataset_share logic through a shared helper), setup_array.
- `lib/storage.sh`: setup_storage calls setup_array after the pools/datasets (content file on
  the fast pool needs it); share helper split so datasets and array folders use it;
  smb_enable also counts array folders.
- `lib/docker.sh` dataset_share_for: also array folders (use: backup → system image).
- `lib/profile_check.py`: SCHEMA `array`, checks (enabled bool, name ^[A-Za-z][A-Za-z0-9]{0,7}$,
  mountpoint, disks by-id, no overlap with pools or each other, parity 1-2, data >= 1,
  create_policy in mergerfs's list, min_free like 50G, folders path relative and safe, uses
  backup only once overall, 0700 for backup).
- `profiles/profile.yaml`: `array:` block, enabled false, with a full example.

## Tests
- tests/test-profile.py: array enabled valid; overlap with a pool; 3 parity; bad name.
- VM: profile variant tmp/perfil-vm-array (tank pool removed, array bulk: data WD1+WD2,
  parity WD4; folders media/downloads/backups), full install from `deraid-limpio`, rerun = 0
  changes, then add WD3 as data and rerun, epmfs check, snapraid sync/status (tmp/arraytest.sh).
