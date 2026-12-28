# Block: storage — ZFS tiers, folders, shares (F4)
Reference (0.18): `git show 8d6dc27:lib/storage.sh` (pool_create, mountpoint_ready, disk_state,
pool_tune, dataset_ensure, folder_perms, share_setup, smb_enable). DATA SAFETY FIRST: no
destructive command runs without a destructive Change confirmed by typing the pool name.

## Disk states (system/disks.py `state(byid) -> free|data|busy|missing`)
- missing: /dev/disk/by-id/<name> absent.
- busy: the name appears in `zpool status -P`, or the disk or any partition has a mountpoint
  (`lsblk -nro MOUNTPOINT <dev>`), or it holds the system (`findmnt -no SOURCE /` parent).
- data: more than one lsblk line (partitions) or `wipefs -n <dev>` lists signatures.
- free: none of the above.

## Pools (fast always; hdd when type: zfs)
| # | Step id | check (None when…) | apply | Notes |
|---|---|---|---|---|
| 1 | storage.pool:<p> | `zpool list -H -o name <p>` succeeds | if `zpool import` lists `pool: <p>` and import ≠ false → `zpool import <p>`; else create (below) | plan text says import or create, and which disks |
| 1b | (create) | — | every disk: missing → Fatal E-DISK-MISSING; busy → Fatal E-DISK-BUSY; data → needs wipe: true AND typed confirmation (destructive Change, confirm=<p>) then `wipefs -a`; mountpoint guard (below); `zpool create -o ashift=12 -O compression=lz4 -O atime=off -O xattr=sa -O acltype=posixacl -O mountpoint=<mp> <p> [mirror|raidzN] /dev/disk/by-id/…` (stripe = no keyword) | verify: pool ONLINE, mountpoint mounted |
| 2 | storage.pool-props:<p> | compression lz4, atime off, xattr sa, acltype posix(acl) | `zfs set` each | |
| 3 | storage.autotrim:<fast> | fast pool autotrim on | `zpool set autotrim=on` | fast tier only |
| 4 | storage.block-cloning:<p> | feature@block_cloning enabled/active or unsupported | ask "Turn on block cloning on <p> (instant moves between datasets; cannot be undone)?" → `zpool set feature@block_cloning=enabled` ; no → warning, step counts as done (state flag) | not with --yes silently: --yes = yes |
| 5 | storage.dataset:<path> (fixed places + folders on zfs tiers, parents first) | `zfs list <path>` exists and every wanted property equals `zfs get -H -o value` | create: `zfs create -o k=v … <path>`; existing: `zfs set k=v` per differing property | if the target folder already exists with files and is not a mountpoint → Fatal E-STORAGE-OVERLAP (move by hand) |
| 6 | storage.owner:<path> | owner/group/mode match `stat`; with acl: `getfacl` has `group:<g>:rwx` and default entries | `chown`, `chmod`, `setfacl -m g:<g>:rwx -d -m u::rwx,g::rwx,g:<g>:rwx,o::---` on the folder and each subfolder (mkdir first) | ShareMgmt `mode` does not chmod: OMVE does it |
| 7 | storage.discover | every OMVE dataset is in `conf.system.filesystem.mountpoint` (fsname = dataset path) | `Zfs.doDiscover {"addMissing": true, "deleteStale": false}` | OMV must see datasets before shares |
| 7b | storage.smb-restart | (any share with smb) /etc/systemd/system/smbd.service.d/10-omve.conf = Restart=on-failure, RestartSec=30 | write + daemon-reload | OMV restarts Samba in bursts: one can hang and time out (specs/review-2026-12-22.md, R9) |
| 8 | storage.smb-on | (any share with smb) `SMB.getSettings` enable true and extraoptions contains `auth_audit` | `SMB.setSettings` with enable true and extraoptions + `log level = <loglevel> auth_audit:2` | auth_audit feeds SpyTower Eventos |
| 9 | storage.share:<name> | `conf.system.sharedfolder` has <name> with mntentref = the dataset's mntent uuid and reldirpath "/" | `ShareMgmt.set {uuid: NEW_UUID or existing, name, reldirpath: "/", comment: "OMVE", mntentref, mode: "775"}` | mntent uuid: `conf.system.filesystem.mountpoint` where fsname == dataset path |
| 10 | storage.share-privs:<name> | (smb) privileges = smb.user perms 7 | `ShareMgmt.setPrivileges {uuid, privileges: [{type: "user", name, perms: 7}]}` | |
| 11 | storage.smb-share:<name> | `conf.service.smb.share` has one with sharedfolderref = share uuid | `SMB.setShare {uuid: NEW_UUID, enable: true, sharedfolderref, comment: "OMVE", guest: "no", readonly: false, browseable: true, recyclebin: false, recyclemaxsize: 0, recyclemaxage: 0, hidedotfiles: true, inheritacls: true, inheritpermissions: false, easupport: false, storedosattributes: false, hostsallow: "", hostsdeny: "", audit: false, timemachine: false, extraoptions: ""}` | |
| 12 | storage.apply | Config.isDirty false | apply_changes | |
| 12b | storage.smb-running (after storage.apply) | smbd.service active | reset-failed + restart | R9 |
| 13 | storage.guard:<mp> | see "Mountpoint guard" | | |

## Fixed-place datasets (fast pool `F`, hdd zfs pool `H`)
`F/apps` (compression zstd) + `F/apps/<app>` per app (+ app child
datasets from app.yaml) · `F/vms` (recordsize 64K, only features.vms) · `F/omve` (0700 root) ·
backups (storage.yaml `backups:`): `H/backups` or `F/backups` when no hdd tier (0700 root, share
`backups`, no smb) — with an array the backups folder is made by the array block on `backups.disk`. Folders of storage.yaml on a zfs tier =
datasets `<pool>/<path>` with their `zfs:` properties; `recordsize 1M` is NOT implied.

## Mountpoint guard (AC15) — prove in the VM first (task T4.1)
Goal: if a pool/array is missing at boot, nothing (OMV salt, Docker, apps) writes into the empty
mountpoint folder on the system disk.
- Before the first mount of `/mnt/<pool>` (pool create/import) and of the array mountpoint: the
  folder must be empty (files → Fatal E-STORAGE-NOTEMPTY; only empty sub-folders → removed),
  then `chattr +i <mp>` on the EMPTY underlying folder.
- check(): state has `guard:<mp>` (set right after chattr, before the first mount); when the
  mountpoint is NOT mounted, also `lsattr -d <mp>` shows `i`. While mounted, the underlying
  folder cannot be seen safely (no unmount tricks): trust the state flag.
- An existing pool already mounted without a guard (e.g. imported earlier): warning "guard not
  set: export/reboot needed", never an unmount by OMVE.
- Test: export the pool (or `zpool set cachefile=none` + reboot), check `touch <mp>/x` fails and
  that docker apps with binds there fail to start instead of writing to /.
- If ZFS/OMV refuse to mount on an immutable folder → fallback: no chattr; instead a systemd
  drop-in `RequiresMountsFor=` for docker.service and for OMV's share units, and a boot check in
  SpyTower. Write down the result in CONTEXT.md and this file.

## T4.1 result (VM, 2026-12-10)
chattr +i on the EMPTY folder works: `zpool create`/`import` mount on it, child datasets are
created inside the mounted pool; with the pool missing (`cachefile=none` + reboot) `touch` and
`mkdir` under the mountpoint fail ("Operation not permitted"), OMV's `mnt-<pool>.mount` fails
(expected). No fallback needed. While mounted `lsattr -d` shows the pool root's attributes.

## Traps (keep)
- `zpool export` of a pool OMV uses says "busy": to simulate a missing pool use
  `zpool set cachefile=none <pool>` + reboot.
- OMV/Docker recreate share folders under a missing pool's mountpoint at boot (why the guard exists).
- A shared bind of / + lazy umount propagated to the real mount: any job that binds or unmounts
  runs inside `unshare --mount --propagation private`.
- Pools: only data vdevs. Never `zpool add` automatically except a NEW vdev listed in the profile
  for an existing pool (grow, AC13): step `storage.grow:<p>` = vdevs in profile not in
  `zpool status -P` → destructive-free `zpool add <p> <type> <disks>` after typed confirmation
  (adding a vdev cannot be undone); the disks must be free/data rules as above.
