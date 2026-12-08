# 0.15 — Plan
Versions on the VM (OMV 8.8.3): borgbackup 1.4.0, openmediavault-borgbackup 8.2.3.

- Profile: `backup:` {enabled, passphrase, keep, check_day, exclude}, `nightly.time`, dataset
  `backup: false`; lib/profile_check.py check_backup (one use: backup, not on the fast pool).
- lib/backup.sh (Block 9, `omve backup [--now]`, end of run_blocks): backup_location (dataset
  mountpoint, or array folder on data[0] through array_mntent), backup_passphrase (profile →
  secrets → /etc/omve/backup.pass → generated into /root/omve.secrets), backup_repo (borg init
  repokey-blake2 once, else `borg info` must open it; only then /etc/omve/backup.pass 0600),
  backup_register (shared folder omve-backups = <backup>/borg/, BorgBackup.setRepo skipinit:
  the plugin's own init would use keyfile mode = key on the system disk), backup_write_conf
  (/etc/omve/nightly.json), nightly_install (sbin/omve-nightly → /usr/local/sbin, timer).
- sbin/omve-nightly: dumps (docker ps label omve.backup.db; postgres pg_dumpall, mariadb
  dump with MYSQL_PWD, sqlite via python3 sqlite3 backup on the host path from docker inspect)
  → `zfs snapshot -r <pool>@omve-nightly` → `unshare -m` + tmpfs tree + `mount -t zfs -o ro
  ds@snap TREE/ds` parents first (children mount on their empty mountpoint dir inside the
  parent's snapshot; a dir cannot be created there) → `cd TREE && borg create pools...` →
  destroy snapshots → prune (glob omve-*) + compact → archives + repo size. Borg cache on the
  fast pool (<pool>/.omve-cache, excluded) so the system disk is not written. Result JSON merged
  with jq (`put`), running flag + EXIT trap.
- array: the `use: backup` folder's share points to the first data disk (share_setup now moves
  an existing share when mntentref/reldirpath differ).
