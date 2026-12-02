# Block 3 — Storage from the profile
Status: done (tested on VM 2026-11-28)

## Goal
Describe pools and datasets in the profile and let OMVE build them the same way every time:
pools (checked, imported or created with guards), base properties, datasets with properties,
folders, owner/ACL, OMV shared folders and Samba. Never deletes or moves data.

## Profile
```yaml
pools:    [{name, role: bulk|fast, mountpoint, create: [{mirror|raidz|...: [by-id names]}], wipe: false}]
datasets: [{path, properties: {zfs props}, folders: [..], owner: {group, mode, acl},
            share: {name, samba: [users]}, use: compose|docker-data|vms}]
```

## Acceptance criteria (all checked on the VM)
- AC1: Existing pool → checked; exported pool → imported; missing pool → created only from
  `create` (by-id disks), with compression=lz4, atime=off, xattr=sa, acltype=posixacl, ashift 12.
- AC2: A disk in use (pool member / mounted) stops the script. A disk with partitions or
  signatures needs `wipe: true` AND typing the pool name in a terminal.
- AC3: Base properties set on existing pools when different; block cloning enabled after a
  yes/no question (cannot be undone).
- AC4: Datasets created with their properties or updated; never over a non-empty folder
  (stops and says to migrate by hand).
- AC5: Folders, root:<group>, mode and default ACL (group rwx) as declared.
- AC6: Zfs.doDiscover registers every dataset in OMV; shared folders created on dataset roots
  (ShareMgmt.set), privileges for the listed Samba users (rw), Samba enabled and one share per
  dataset with `samba` (inherit ACLs, no guests).
- AC7: `--dry-run` prints every change and changes nothing. Second run changes nothing.
- AC8: `omve storage` runs only this block; `omve install` runs it after Block 2.
- AC9 (v0.3): `owner.user` sets the folder owner, so per-service datasets (e.g.
  flash/docker/transmission and its incomplete/) exist with the right owner before the
  first `up`.

## Verified
Pools created from scratch on 6 VM disks; dry-run; idempotent re-run; disk-in-use and
folder-with-data guards; OMV mount entries and shared folders; Samba: smbuser writes (file
gets group omve-media rwx), sysadmin NT_STATUS_ACCOUNT_DISABLED, guest denied, docker not
shared.

## Not verified
Disk wipe path (`wipe: true` + typed confirmation), importing an exported pool, raidz layouts.

## Destructive path tested (2026-11-29)
Scenario = fresh install: tank's disks hold an old pool that is importable but not imported
(`zpool set cachefile=none` + reboot in the VM; `zpool export` was refused as "busy").
Three bugs found and fixed:
- `import: false` was ignored: jq `.import // true` turns false into true (`//` treats false
  as empty). Now `jq -r '.import'` != "false".
- The typed confirmation could never be answered: pool_create runs inside
  `while read ... done < <(cfg_json '.pools')`, so stdin is the pool list (-t 0 false; `read`
  would eat the list). Every prompt (ask, ask_strict, get_password, wipe confirmation) now
  checks `have_tty` and reads from /dev/tty.
- `zpool create` refused a non-empty mountpoint: OMV/Docker recreate share folders at boot
  while the pool is missing. mountpoint_ready (before any wipe): empty folders are removed;
  any file, or something mounted there, stops the script with no disk touched.
Results on the VM: no wipe → stops; --dry-run → lists the disks and the zpool create; no
terminal → stops; wrong name ("tnak") → stops, disks intact; a file in /mnt/tank → stops
before wiping; right name → wipefs, pool recreated, datasets/owners/ACLs/OMV shares/Samba
rebuilt; second run → "Pool tank presente", no prompt; pool in zpool.cache (imports at boot).
